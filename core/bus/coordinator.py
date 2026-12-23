"""The coordinator: check the policy, split the question, send tasks over Kafka, wait, merge.

It is the only agent with memory and the only one that talks to the user.

Policy first (step 17). Every request goes through the `policy` specialist BEFORE anything reads patient
data, with the user's own words (plus the conversation so far, so a role stated earlier still applies).
The planner cannot skip this step, because it is plain code and not a model decision:
  DENIED                         -> stop, answer with the policy text, no patient data is read
  policy did not answer in time  -> stop (fail closed: an unverified request is not run)
  anything else                  -> go on; the policy text travels to the final answer as binding conditions
"""

import asyncio
import json
import re
import time

from core import llm, roles
from core.bus import kafka, memory
from core.bus.messages import TOPIC_RESULTS, TOPIC_TASKS, Envelope, new_id

POLICY_REQUEST = """{auth}{history}User message (verbatim): "{question}"

1. If the message is a question about the organisation's policies, answer it from the documents.
2. If it asks for patient information, say whether the role stated in the conversation may receive it and under \
which conditions (thresholds, approvals, what must be withheld). If no role is stated anywhere, answer \
DEPENDS_ON_ROLE and say which roles may and may not receive it; answer DENIED only if no role may receive it. \
Questions about FHIR syntax or the specification are not requests for patient information. A count or other aggregate is not a direct identifier: judge it by the \
de-identification rules, including any minimum group size.
Start with the DECISION line."""

PLANNER_PROMPT = """You split a question for a healthcare data assistant. There is one specialist, "data": it \
queries the local synthetic patient server (counts, values, dates, medications, conditions) AND answers questions \
about the FHIR specification (search parameters, prefixes, how to build a query). Access rules are checked \
elsewhere; do not worry about them.
List the sub-questions that need patient data, in order (at most 3). Rules:
- Copy the user's own words. Keep every constraint they gave (dates, numbers, output format). Do NOT add roles, \
names, patient ids or facts the user did not state, and leave out the part of the question about who may see \
or share something.
- Every sub-question must be self-contained (the specialist sees nothing else).
- If the question needs neither patient data nor FHIR knowledge (for example it only asks about policy), return \
an empty list.
- Set "after_previous": true on a task only if it needs the answer of the tasks before it ("that count", "those \
patients"). Otherwise leave it false: those tasks run in parallel.
Reply with JSON only:
{"tasks": [{"question": "...", "after_previous": false}]}"""

SYNTH_PROMPT = """You merge the answers of specialists into one reply for the user.
Use ONLY what the specialists said. If a specialist abstained or failed, say plainly what could not be \
verified. Never add facts of your own. Be concise.
The [policy] answer is BINDING. If it sets a condition on what may be told to the user (for example a threshold \
below which a number must not be shown), apply it even when the data specialist returned a value that breaks it: \
state what the policy requires instead of the value."""


def _history_text(session_id: str) -> str:
    turns = memory.load(session_id)
    return "\n".join(f"User: {q}\nAssistant: {a}" for q, a in turns)


MERGE_MIN_SECONDS = 30  # the final merge always gets at least this long, even if the specialists used the budget


def plan(question: str, history: str, model: str, timeout: float = 300) -> tuple[list[dict], str]:
    """Ask the model which patient-data sub-questions are needed. An empty list is a valid answer.
    If its JSON is unusable, fall back to sending the whole question to the data specialist."""
    user = (f"Conversation so far:\n{history}\n\n" if history else "") + f"Question: {question}"
    try:
        reply = llm.chat(
            [{"role": "system", "content": PLANNER_PROMPT}, {"role": "user", "content": user}],
            model=model, format="json", temperature=0, num_ctx=8192, timeout=timeout,
        )
        tasks = json.loads(reply["message"]["content"])["tasks"]
        ok = [
            {"specialist": "data", "question": t["question"].strip(), "after_previous": t.get("after_previous") is True}
            for t in tasks
            if isinstance(t, dict) and isinstance(t.get("question"), str) and t["question"].strip()
        ][:3]
        return ok, "llm"
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError, OSError):
        pass
    return [{"specialist": "data", "question": question, "after_previous": False}], "fallback"


def decision_of(result: dict) -> str | None:
    """The policy specialist's verdict ("DECISION: DENIED"), found anywhere in its answer because the model
    sometimes writes a line of reasoning first. If it wrote several, DENIED wins (fail closed)."""
    found = re.findall(r"DECISION:\s*\**\s*([A-Z_]+)", result.get("answer", ""))
    if "DENIED" in found:
        return "DENIED"
    return found[0] if found else None


def policy_verdict(result: dict) -> str:
    """Turn the policy specialist's result into what the coordinator does next: "block", "unverified" or "go"."""
    if result["status"] == "answered":
        return "block" if decision_of(result) == "DENIED" else "go"
    if result["status"] == "abstained":  # "I DON'T KNOW": no policy document covers this request
        return "go"
    return "unverified"  # timeout, error, stuck: we could not check, so the request is not run


def without_decision_line(answer: str) -> str:
    """Drop the DECISION line and any reasoning the model wrote before it."""
    m = re.search(r"DECISION:\s*\**\s*[A-Z_]+\**\s*", answer)
    return answer[m.end():].strip() if m else answer.strip()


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


async def _wait_for(consumer, cid: str, task_ids: set[str], deadline: float) -> dict[str, dict]:
    """Read `results` until every task in `task_ids` has answered or the deadline passes."""
    got: dict[str, dict] = {}
    while len(got) < len(task_ids) and time.monotonic() < deadline:
        try:
            msg = await asyncio.wait_for(consumer.getone(), timeout=max(0.1, deadline - time.monotonic()))
        except TimeoutError:
            break
        env = Envelope.decode(msg.value)
        if env.correlation_id == cid and env.task_id in task_ids:  # ignore other questions' results
            got[env.task_id] = env.payload
    return got


async def ask(question: str, session_id: str, model: str, emit=print, timeout: float = 240, role: str | None = None,
              require_role: bool = False) -> dict:
    """`emit(text)` receives the coordinator's own steps (the Kafka messages are shown by the tracer).

    `role` is the caller's role, set by the program (in a real system: from the authenticated session). It travels
    in every data task so the tool layer can apply disclosure rules (core/disclosure.py) no matter what the model
    or the question says. The policy step is told the role too, and that it overrides what the user claims.
    With `require_role=True` and no role, nothing runs: the coordinator asks who is calling."""
    roles.check(role)
    if require_role and role is None:
        emit("no role supplied and one is required: asking for it, nothing else runs")
        return {"answer": f"Which role are you acting as? One of: {', '.join(roles.ROLES)}.", "results": [],
                "plan_source": "role-required", "correlation_id": None}
    cid = new_id()
    started = time.monotonic()
    deadline = started + timeout  # one budget for the whole question: Kafka waits AND model calls
    history = _history_text(session_id)
    emit(f"memory: {len(memory.load(session_id))} earlier turn(s) loaded for session {session_id}")

    # Listen to results BEFORE sending tasks, so a fast answer cannot be missed.
    consumer = await kafka.start_consumer(TOPIC_RESULTS, group_id=f"coordinator-{cid}", from_start=False)
    producer = await kafka.start_producer()
    try:
        # ---- Step 0: the policy check. Plain code, so no model can decide to skip it. ----
        asked = POLICY_REQUEST.format(auth=f"{roles.announcement(role)} Judge the request for that role.\n\n" if role else "",
                                      history=f"Conversation so far:\n{history}\n\n" if history else "", question=question)
        env = Envelope(session_id, cid, new_id(), "task", "coordinator", {"question": asked})
        await kafka.publish(producer, TOPIC_TASKS["policy"], env)
        got = await _wait_for(consumer, cid, {env.task_id}, deadline)
        policy = got.get(env.task_id) or {"specialist": "policy", "status": "timeout", "answer": f"no answer in {timeout:.0f} s"}
        verdict = policy_verdict(policy)
        emit(f"policy step (always): status={policy['status']} decision={decision_of(policy)} -> {verdict}")
        if verdict != "go":
            if verdict == "block":
                answer = "I can't help with that request. " + without_decision_line(policy["answer"])
            else:
                answer = "I could not verify the access policy for this request, so I did not run it."
            memory.append(session_id, question, answer)
            emit("memory: turn saved")
            return {"answer": answer, "results": [policy], "plan_source": f"policy-{verdict}", "correlation_id": cid}

        # ---- Step 1: which patient-data questions are needed? ----
        tasks, source = await asyncio.to_thread(plan, question, history, model, max(10.0, deadline - time.monotonic()))
        emit(f"plan ({source}): " + ("; ".join(f"{t['specialist']}: {t['question']!r}" for t in tasks) or "no patient data needed"))

        if not tasks and policy["status"] == "abstained":
            # The policy has nothing to say about it, so it is not a policy question. Do not trust an empty
            # plan to mean "nothing to do": send the user's own question to the data specialist.
            tasks, source = [{"specialist": "data", "question": question, "after_previous": False}], "no-task fallback"
            emit("plan was empty and no policy applies: the question goes to data as asked")

        results: list[dict] = [policy]
        previous: list[dict] = []  # results of the stage that just finished
        stages = stages_of(tasks)
        for number, stage in enumerate(stages, start=1):
            if len(stages) > 1:
                emit(f"stage {number}: " + ("in parallel" if len(stage) > 1 else "alone"))
            pending: dict[str, str] = {}
            for t in stage:
                question_to_send = t["question"]
                if t["after_previous"] and number > 1:
                    good = [r for r in previous if r["status"] == "answered"]
                    if not good:  # do not let a specialist guess without the input it was promised
                        emit(f"skipping {t['specialist']}: the step before it did not produce an answer")
                        results.append({"specialist": t["specialist"], "status": "skipped",
                                        "answer": "not run: it depends on a step that did not answer"})
                        continue
                    context = "\n\n".join(f"[{r['specialist']}] {r['answer'][:1500]}" for r in good)
                    question_to_send += f"\n\nContext from an earlier specialist (use it if it helps):\n{context}"
                env = Envelope(session_id, cid, new_id(), "task", "coordinator",
                               {"question": question_to_send, "role": role})
                pending[env.task_id] = t["specialist"]
                await kafka.publish(producer, TOPIC_TASKS[t["specialist"]], env)

            got = await _wait_for(consumer, cid, set(pending), deadline)
            stage_results = []
            for task_id, spec in pending.items():
                if task_id in got:
                    stage_results.append(got[task_id])
                else:
                    emit(f"timeout waiting for specialist-{spec}")
                    stage_results.append({"specialist": spec, "status": "timeout", "answer": f"no answer in {timeout:.0f} s"})
            previous = stage_results
            results.extend(stage_results)
    finally:
        await consumer.stop()
        await producer.stop()

    # What the merge step may see of the policy answer. Abstained = "no document covers this": not news.
    # DEPENDS_ON_ROLE = the role is unknown, so there is no rule to apply: showing it as "binding" made the merge
    # withhold data at random. It is shown only when it is the answer itself (no data task ran) or when it sets
    # conditions that must be applied (ALLOWED / CONDITIONAL).
    data_ran = any(r["specialist"] == "data" for r in results)

    def visible(r: dict) -> bool:
        if r["specialist"] != "policy":
            return True
        return r["status"] == "answered" and (not data_ran or decision_of(r) in {"ALLOWED", "CONDITIONAL"})

    shown = [r for r in results if visible(r)]
    parts = "\n\n".join(f"[{r['specialist']}] status={r['status']}\n{r['answer']}" for r in shown)
    try:
        reply = await asyncio.to_thread(
            llm.chat,
            [{"role": "system", "content": SYNTH_PROMPT},
             {"role": "user", "content": f"Question: {question}\n\nSpecialist answers:\n{parts}"}],
            model=model, temperature=0, num_ctx=8192, timeout=max(MERGE_MIN_SECONDS, deadline - time.monotonic()),
        )
    except OSError as e:  # includes TimeoutError: say so, keep the evidence, and do not save a turn that never happened
        emit(f"merge step failed: {type(e).__name__}")
        return {"answer": "I could not finish composing an answer in the time available, so I am not answering.",
                "results": results, "plan_source": f"{source}+merge-timeout", "correlation_id": cid}
    answer = reply["message"]["content"].strip()
    memory.append(session_id, question, answer)
    emit("memory: turn saved")
    return {"answer": answer, "results": results, "plan_source": source, "correlation_id": cid}
