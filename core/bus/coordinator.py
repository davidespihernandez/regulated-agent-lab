"""The coordinator: split a question, send tasks over Kafka, wait for results, merge them.

It is the only agent with memory and the only one that talks to the user.
"""

import asyncio
import json
import time

from core import llm
from core.bus import kafka, memory
from core.bus.messages import TOPIC_RESULTS, TOPIC_TASKS, Envelope, new_id

PLANNER_PROMPT = """You route questions for a FHIR assistant. There are two specialists:
- "spec": answers from the FHIR specification (syntax, search parameters, rules, how a feature works).
- "data": queries the local synthetic patient server (counts, values, dates, medications).
Split the user's question into the sub-questions each specialist must answer. Every sub-question must be \
self-contained (the specialist sees nothing else). Use only the specialists that are needed. Do not answer.
Reply with JSON only: {"tasks": [{"specialist": "spec" or "data", "question": "..."}]}"""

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
            {"specialist": t["specialist"], "question": t["question"]}
            for t in tasks
            if t.get("specialist") in TOPIC_TASKS and isinstance(t.get("question"), str) and t["question"].strip()
        ]
        if ok and len(ok) == len(tasks) <= 2 and len({t["specialist"] for t in ok}) == len(ok):
            return ok, "llm"
    except (json.JSONDecodeError, KeyError, TypeError, OSError):
        pass
    return [{"specialist": s, "question": question} for s in TOPIC_TASKS], "fallback"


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
    try:
        pending: dict[str, str] = {}
        for t in tasks:
            env = Envelope(session_id, cid, new_id(), "task", "coordinator", {"question": t["question"]})
            pending[env.task_id] = t["specialist"]
            await kafka.publish(producer, TOPIC_TASKS[t["specialist"]], env)

        results: dict[str, dict] = {}
        deadline = time.time() + timeout
        while len(results) < len(pending) and time.time() < deadline:
            try:
                msg = await asyncio.wait_for(consumer.getone(), timeout=max(0.1, deadline - time.time()))
            except TimeoutError:
                break
            env = Envelope.decode(msg.value)
            if env.correlation_id == cid and env.task_id in pending:  # ignore other questions' results
                results[env.task_id] = env.payload
        for task_id, spec in pending.items():
            if task_id not in results:
                results[task_id] = {"specialist": spec, "status": "timeout", "answer": f"no answer in {timeout:.0f} s"}
                emit(f"timeout waiting for specialist-{spec}")
    finally:
        await consumer.stop()
        await producer.stop()

    parts = "\n\n".join(f"[{r['specialist']}] status={r['status']}\n{r['answer']}" for r in results.values())
    reply = await asyncio.to_thread(
        llm.chat,
        [{"role": "system", "content": SYNTH_PROMPT},
         {"role": "user", "content": f"Question: {question}\n\nSpecialist answers:\n{parts}"}],
        model=model, temperature=0, num_ctx=8192,
    )
    answer = reply["message"]["content"].strip()
    memory.append(session_id, question, answer)
    emit("memory: turn saved")
    return {"answer": answer, "results": list(results.values()), "plan_source": source, "correlation_id": cid}
