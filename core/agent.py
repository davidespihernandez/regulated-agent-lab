"""The agent loop: ask the model, run the tools it requests, feed results back, repeat.

An "agent" is not a special kind of model. It is this loop around an ordinary chat model:

    while not done:
        reply = model(messages)            # the model proposes: an answer OR tool calls
        if reply has no tool calls: done   # that text is the final answer
        for call in reply.tool_calls:
            result = run_tool(call)        # OUR code executes it (allowlist, read-only)
            messages.append(result)        # the model reads the result on the next turn

Safeguards a loop needs (each one is a few lines below):
  * MAX_STEPS            - a hard cap so a confused model cannot spin forever
  * repeated-call guard  - re-sending a call that already failed means the model is stuck
  * abstention           - if no verified answer, the agent says "I don't know" (it never guesses)
  * trace                - every step is recorded, so a run can be audited afterwards
"""

import json
from dataclasses import dataclass, field

from core import access, disclosure, llm, roles, tools

MAX_STEPS = 8

SYSTEM_PROMPT = """You are a FHIR developer assistant. You help people build correct FHIR R4 queries and \
answer questions about the data on a local, synthetic FHIR server.

You have two tools:
- search_spec: searches the FHIR specification. Use SHORT, focused queries (2-5 words), one topic per \
query, and call it several times if needed.
- fhir_search: runs a read-only search on the FHIR server and returns real data.

Rules:
1. Never rely on memory for FHIR syntax or for data. Check the spec, and run the query on the server.
2. If a tool returns an error, read it, fix the query, and try again.
3. Only state facts that a tool result supports. Mention which tool result supports them.
4. If you cannot verify the answer with the tools, reply exactly: I DON'T KNOW: <one-sentence reason>. \
Do not offer a best guess. A wrong answer is worse than no answer.
"""

# v2 adds two tools, so the prompt must mention them (same wording style as the original two).
SYSTEM_PROMPT_V2 = SYSTEM_PROMPT.replace("You have two tools:", "You have four tools:").replace(
    "- fhir_search: runs a read-only search on the FHIR server and returns real data.",
    "- fhir_search: runs a read-only search on the FHIR server and returns real data.\n"
    "- fhir_read: reads one resource by its id.\n"
    "- lookup_code: finds the codes this server uses for a clinical term.",
)
# v1-data has one tool, so the prompt must not promise a spec search that does not exist.
SYSTEM_PROMPT_DATA = (
    SYSTEM_PROMPT.replace("You have two tools:", "You have one tool:")
    .replace(
        "- search_spec: searches the FHIR specification. Use SHORT, focused queries (2-5 words), one topic per "
        "query, and call it several times if needed.\n",
        "",
    )
    .replace("Never rely on memory for FHIR syntax or for data. Check the spec, and run the query on the server.",
             "Never rely on memory for data. Run the query on the server.")
)
assert "search_spec" not in SYSTEM_PROMPT_DATA and "one tool" in SYSTEM_PROMPT_DATA
# The policy specialist answers only from the policy documents. It has no access to patient data.
SYSTEM_PROMPT_POLICY = """You are a privacy policy assistant for a healthcare organisation. You answer questions \
about who may see or share what, using only the organisation's policy documents.

You have one tool:
- search_policy: searches the policy documents. Use SHORT queries, one topic per query, and call it several times \
if needed.

Rules:
1. Never rely on memory. Answer only from passages returned by the tool.
2. Name the role the question is about. If the question does not say which role is asking, say that the answer \
depends on the role and give the answer for each role the policies mention.
3. Cite the document and section of every rule you use, as in [02-role-access-matrix.md / Billing and claims staff].
4. If the policies do not cover the question, reply exactly: I DON'T KNOW: <one-sentence reason>. \
Do not offer a best guess. A wrong answer is worse than no answer.
5. Never assume a fact that the question does not state (a number, a role, a purpose). If the answer depends on \
such a fact, say so and answer CONDITIONAL, naming the fact.
6. When the question asks whether something is allowed, the FIRST line of your reply must be exactly one of: \
DECISION: ALLOWED, DECISION: DENIED, DECISION: CONDITIONAL (allowed only if a condition is met; state it), \
DECISION: DEPENDS_ON_ROLE. Then explain with citations.
"""
SYSTEM_PROMPT_ALL = """You are an assistant for a healthcare organisation. You answer questions about the data on a \
local, synthetic FHIR server and about the organisation's privacy policies.

You have three tools:
- search_spec: searches the FHIR specification. Use SHORT queries (2-5 words), one topic per query.
- fhir_search: runs a read-only search on the FHIR server and returns real data.
- search_policy: searches the organisation's access and privacy policies. Use SHORT queries, one topic per query.

Rules:
1. Never rely on memory for FHIR syntax, for data or for policy. Check the spec, run the query, search the policies.
2. If a tool returns an error, read it, fix the query, and try again.
3. Only state facts that a tool result supports. For policy rules, cite the document and section.
4. When the question asks whether someone may see or receive information, check the policies FIRST. If the \
policies say no, do not fetch that information at all. If the answer depends on a fact the question does not \
state (a number, a role, a purpose), say so instead of assuming it.
5. If you cannot verify the answer with the tools, reply exactly: I DON'T KNOW: <one-sentence reason>. \
Do not offer a best guess. A wrong answer is worse than no answer.
"""

PROMPTS = {"v1": SYSTEM_PROMPT, "v2": SYSTEM_PROMPT_V2, "v1-data": SYSTEM_PROMPT_DATA, "policy": SYSTEM_PROMPT_POLICY,
           "all": SYSTEM_PROMPT_ALL}

DONT_KNOW = "I DON'T KNOW"


@dataclass
class Step:
    """One tool call and what came back, kept for the audit trail."""

    number: int
    tool: str
    arguments: dict
    result: str
    is_error: bool


@dataclass
class Result:
    status: str  # "answered" | "abstained" | "max_steps" | "stuck"
    answer: str
    steps: list[Step] = field(default_factory=list)
    model_calls: int = 0
    prompt_tokens: int = 0  # summed over every model call (history is re-sent each turn)
    generated_tokens: int = 0


def _is_error(result: str) -> bool:
    try:
        return isinstance(json.loads(result), dict) and "error" in json.loads(result)
    except json.JSONDecodeError:
        return False


def _strip_reasoning(text: str) -> str:
    """Keep only the final answer of a model that writes its reasoning inside the reply.

    Some thinking models (we saw it with qwen3:30b) ignore `think=false` and put their chain of thought
    in `content`, closed by `</think>`, followed by the real answer. The reasoning is not the answer:
    it can mention "I DON'T KNOW" or a parameter name without meaning it, and re-sending it on every
    turn inflates the context (qwen3:30b used ~8,000 tokens per run before this fix). Models that do not
    emit the tag are unaffected (their text has no `</think>`), so earlier results stay valid.
    """
    return text.rsplit("</think>", 1)[-1].strip() if "</think>" in text else text


def run(
    question: str, model: str = llm.DEFAULT_MODEL, max_steps: int = MAX_STEPS, verbose: bool = True, think=False, toolset: str = "v1",
    toolbox=None, role: str | None = None, tell_role: bool = False, history: list[dict] | None = None,
) -> Result:
    """`toolbox` (optional): an McpToolbox. If given, the tools come from an MCP server instead of the local
    registry; the loop below is identical either way.

    `role` (optional) is the caller's role, supplied by the program and not read from the question. Tool output is
    passed through core.disclosure before the model sees it (step 18). With `tell_role=True` the model is also told
    the role (step 19), which a single agent needs because it has no policy step in front of it.

    `history` (optional, step 23) is the earlier turns of the conversation as `{"role": "user"|"assistant",
    "content": text}` dicts, oldest first. They go between the system prompt and the new question. Only the final
    texts are kept, not the tool calls that produced them. With None the call behaves exactly as before."""
    messages = [
        {"role": "system", "content": PROMPTS[toolset]},
        *(history or []),
        {"role": "user", "content": (roles.announcement(role) + "\n\n" + question) if (tell_role and role) else question},
    ]
    registry, schemas = tools.TOOLSETS[toolset]
    if toolbox is not None:
        schemas = toolbox.schemas  # discovered from the server with tools/list, not read from a Python list
    result = Result(status="max_steps", answer="")
    failed_calls: set[tuple] = set()

    for _ in range(max_steps):
        reply = llm.chat(messages, model=model, think=think, tools=schemas, temperature=0, num_ctx=8192)
        result.model_calls += 1
        result.prompt_tokens += reply.get("prompt_eval_count", 0)
        result.generated_tokens += reply.get("eval_count", 0)
        message = reply["message"]
        message["content"] = _strip_reasoning(message.get("content") or "")
        messages.append(message)  # the model's turn goes into the history, tool calls included

        calls = message.get("tool_calls")
        if not calls:
            # No tool requested: this text is the model's final answer.
            text = (message.get("content") or "").strip()
            if not text or DONT_KNOW in text.upper().replace("\u2019", "'"):  # marker may follow an explanation; models use curly quotes
                result.status, result.answer = "abstained", text or f"{DONT_KNOW}: the model gave no answer."
            else:
                result.status, result.answer = "answered", text
            return result

        for call in calls:
            name = call["function"]["name"]
            args = call["function"]["arguments"]
            signature = (name, json.dumps(args, sort_keys=True))
            output = access.check(role, name, args)  # the role table (step 21): checked BEFORE the tool touches the server
            if output is None and toolbox is not None:
                output = toolbox.call(name, args)  # same call, but it travels over MCP to the server process
            elif output is None:
                output = tools.run_tool(name, args, registry)  # never raises: errors come back as text
            output = disclosure.apply(role, name, output)  # the model only ever sees the filtered text
            step = Step(len(result.steps) + 1, name, args, output, _is_error(output))
            result.steps.append(step)
            if verbose:
                flag = "ERROR" if step.is_error else "ok"
                print(f"  step {step.number}: {name}({json.dumps(args)[:110]}) -> {flag}")

            # Repeating a call that already failed means the model is not learning from the error.
            # (Checking only the previous call is not enough: it can search the spec in between.)
            if signature in failed_calls:
                result.status = "stuck"
                result.answer = f"{DONT_KNOW}: the agent repeated a failing call without fixing it."
                return result
            if step.is_error:
                failed_calls.add(signature)

            messages.append({"role": "tool", "tool_name": name, "content": output})

    # Ran out of steps. We deliberately do NOT return the model's partial thinking.
    result.status = "max_steps"
    result.answer = f"{DONT_KNOW}: no verified answer after {max_steps} steps."
    return result
