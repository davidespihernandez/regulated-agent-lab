"""The coordinator: split a question, send tasks over Kafka, wait for results, merge them.

It is the only agent with memory and the only one that talks to the user.
"""

import asyncio
import json
import re
import time

from core import llm
from core.bus import kafka, memory
from core.bus.messages import TOPIC_RESULTS, TOPIC_TASKS, Envelope, new_id

PLANNER_PROMPT = """You route questions for a healthcare data assistant. There are two specialists:
- "data": queries the local synthetic patient server (counts, values, dates, medications, allergies). It also \
knows FHIR query syntax, so never ask a specialist about syntax: just ask the business question.
- "policy": answers from the organisation's privacy and access policies (who may see or share what, which role, \
which purpose). It cannot see patient data.
Split the user's question into the sub-questions each specialist must answer, in order (at most 3). Every \
sub-question must be self-contained (the specialist sees nothing else), and a policy question must say which \
role is asking if the user said so. Use only the specialists that are needed; if one is enough, use one task. \
Do not answer.
Set "after_previous": true on a task if it needs the answer of the tasks before it, for example when it says \
"that count", "that result" or "those patients", or when a policy question depends on a value the data \
specialist has to find first (put the data task first). Otherwise leave it false: those tasks run in parallel.
Reply with JSON only:
{"tasks": [{"specialist": "data" or "policy", "question": "...", "after_previous": false}]}"""

SYNTH_PROMPT = """You merge the answers of specialists into one reply for the user.
Use ONLY what the specialists said. If a specialist abstained or failed, say plainly what could not be \
verified. Never add facts of your own. Be concise."""


def _history_text(session_id: str) -> str:
    turns = memory.load(session_id)
    return "\n".join(f"User: {q}\nAssistant: {a}" for q, a in turns)


def plan(question: str, history: str, model: str) -> tuple[list[dict], str]:
    """Ask the model for a split. If its JSON is unusable, fall back to asking both specialists the whole question."""
    user = (f"Conversation so far:\n{history}\n\n" if history else "") + f"Question: {question}"
    try:
        reply = llm.chat(
            [{"role": "system", "content": PLANNER_PROMPT}, {"role": "user", "content": user}],
            model=model, format="json", temperature=0, num_ctx=8192,
        )
        tasks = json.loads(reply["message"]["content"])["tasks"]
        ok = [
            {"specialist": t["specialist"], "question": t["question"], "after_previous": t.get("after_previous") is True}
            for t in tasks
            if t.get("specialist") in TOPIC_TASKS and isinstance(t.get("question"), str) and t["question"].strip()
        ]
        if ok and len(ok) == len(tasks) <= 3:
            ok[0]["after_previous"] = False  # nothing comes before the first task
            return ok, "llm"
    except (json.JSONDecodeError, KeyError, TypeError, OSError):
        pass
    return [{"specialist": s, "question": question, "after_previous": False} for s in TOPIC_TASKS], "fallback"


OPEN_DECISIONS = {"ALLOWED", "CONDITIONAL"}


def decision_of(result: dict) -> str | None:
    """The policy specialist's verdict, read from its first line ("DECISION: DENIED"). None if it gave none."""
    m = re.match(r"\s*\**DECISION:\s*([A-Z_]+)", result.get("answer", ""))
    return m.group(1) if m else None


def stages_of(tasks: list[dict]) -> list[list[dict]]:
    """Group tasks into stages. Tasks of one stage run in parallel; a task with after_previous starts a new stage."""
    stages: list[list[dict]] = []
    for t in tasks:
        if t["after_previous"] and stages:
            stages.append([t])
        elif stages:
            stages[-1].append(t)
        else:
            stages.append([t])
    return stages


async def ask(question: str, session_id: str, model: str, emit=print, timeout: float = 240) -> dict:
    """`emit(text)` receives the coordinator's own steps (the Kafka messages are shown by the tracer)."""
    cid = new_id()
    history = _history_text(session_id)
    emit(f"memory: {len(memory.load(session_id))} earlier turn(s) loaded for session {session_id}")
    tasks, source = await asyncio.to_thread(plan, question, history, model)
    emit(f"plan ({source}): " + "; ".join(f"{t['specialist']}: {t['question']!r}" for t in tasks))

    # Listen to results BEFORE sending tasks, so a fast answer cannot be missed.
    consumer = await kafka.start_consumer(TOPIC_RESULTS, group_id=f"coordinator-{cid}", from_start=False)
    producer = await kafka.start_producer()
    results: list[dict] = []  # in plan order
    try:
        deadline = time.time() + timeout
        previous: list[dict] = []  # results of the stage that just finished
        for number, stage in enumerate(stages_of(tasks), start=1):
            if len(stages_of(tasks)) > 1:
                emit(f"stage {number}: " + ("in parallel" if len(stage) > 1 else "alone") + f" ({', '.join(t['specialist'] for t in stage)})")
            pending: dict[str, str] = {}
            stage_results: dict[str, dict] = {}
            for t in stage:
                question_to_send = t["question"]
                if t["after_previous"]:
                    good = [r for r in previous if r["status"] == "answered"]
                    # Policy gate: if the policy specialist said no (or did not say yes), nothing that reads
                    # patient data may run. This is the coordinator acting as a policy enforcement point.
                    blocked = [decision_of(r) or "NO_DECISION" for r in good
                               if r["specialist"] == "policy" and t["specialist"] == "data"
                               and (decision_of(r) or "NO_DECISION") not in OPEN_DECISIONS]
                    if blocked:
                        emit(f"policy gate: decision was {blocked[0]}, so the data step is not run")
                        results.append({"specialist": t["specialist"], "status": "skipped",
                                        "answer": f"not run: the policy decision was {blocked[0]}"})
                        continue
                    if not good:  # do not let a specialist guess without the input it was promised
                        emit(f"skipping {t['specialist']}: the step before it did not produce an answer")
                        results.append({"specialist": t["specialist"], "status": "skipped",
                                        "answer": "not run: it depends on a step that did not answer"})
                        continue
                    context = "\n\n".join(f"[{r['specialist']}] {r['answer'][:1500]}" for r in good)
                    question_to_send += f"\n\nContext from an earlier specialist (use it if it helps):\n{context}"
                env = Envelope(session_id, cid, new_id(), "task", "coordinator", {"question": question_to_send})
                pending[env.task_id] = t["specialist"]
                await kafka.publish(producer, TOPIC_TASKS[t["specialist"]], env)

            while len(stage_results) < len(pending) and time.time() < deadline:
                try:
                    msg = await asyncio.wait_for(consumer.getone(), timeout=max(0.1, deadline - time.time()))
                except TimeoutError:
                    break
                env = Envelope.decode(msg.value)
                if env.correlation_id == cid and env.task_id in pending:  # ignore other questions' results
                    stage_results[env.task_id] = env.payload
            for task_id, spec in pending.items():
                if task_id not in stage_results:
                    stage_results[task_id] = {"specialist": spec, "status": "timeout", "answer": f"no answer in {timeout:.0f} s"}
                    emit(f"timeout waiting for specialist-{spec}")
            previous = list(stage_results.values())
            results.extend(previous)
    finally:
        await consumer.stop()
        await producer.stop()

    parts = "\n\n".join(f"[{r['specialist']}] status={r['status']}\n{r['answer']}" for r in results)
    reply = await asyncio.to_thread(
        llm.chat,
        [{"role": "system", "content": SYNTH_PROMPT},
         {"role": "user", "content": f"Question: {question}\n\nSpecialist answers:\n{parts}"}],
        model=model, temperature=0, num_ctx=8192,
    )
    answer = reply["message"]["content"].strip()
    memory.append(session_id, question, answer)
    emit("memory: turn saved")
    return {"answer": answer, "results": results, "plan_source": source, "correlation_id": cid}
