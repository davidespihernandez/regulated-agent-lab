"""Step 6: tools. The model asks, our code runs.

  A. what the model is shown (the tool schemas)
  B. the tools called directly by us, to see their real output
  C. the safety rules in action (things the tools refuse)
  D. a full round trip driven by the model: question -> tool call -> result -> answer

Run:   uv run python steps/06_tools.py
Needs: Ollama (qwen3:8b), the FHIR server from step 4 and the index from step 5.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import fhir, tools  # noqa: E402
from core.llm import chat  # noqa: E402

# A real patient id from the server (ids can change if the server is reloaded).
PID = fhir.entries(fhir.search("Patient", _count=1))[0]["id"]

SYSTEM = (
    "You are a FHIR developer assistant. You have a read-only FHIR server with synthetic patients and a "
    "search over the FHIR specification. Use the tools to get facts; never invent data or parameter names."
)
OPTIONS = {"temperature": 0, "num_ctx": 8192}


def section(title: str) -> None:
    print(f"\n{'=' * 100}\n{title}\n{'=' * 100}")


def short(text: str, n: int = 600) -> str:
    return text if len(text) <= n else text[:n] + f"... [{len(text) - n} more characters]"


def part_a() -> None:
    section("A. What the model is shown: tool descriptions + JSON Schema")
    print(json.dumps(tools.SCHEMAS[1], indent=2))


def part_b() -> None:
    section("B. Calling the tools ourselves")
    print("search_spec('sort search results'):\n", short(tools.run_tool("search_spec", {"query": "sort search results", "k": 1}), 500))
    print(f"\nfhir_search(Observation, 3 newest of patient {PID}):")
    print(short(tools.run_tool("fhir_search", {"resource_type": "Observation", "query": f"patient={PID}&_sort=-date&_count=3"})))


def part_c() -> None:
    section("C. Safety rules: what the tools refuse (the error is returned as text, nothing crashes)")
    attempts = [
        ("resource outside the allowlist", {"resource_type": "AuditEvent", "query": ""}),
        ("path trick", {"resource_type": "Patient/1421/../../metadata", "query": ""}),
        ("odd parameter name", {"resource_type": "Patient", "query": "x y=1"}),
        ("_include not supported", {"resource_type": "Observation", "query": "_include=Observation:patient"}),
        ("huge page requested", {"resource_type": "Patient", "query": "_count=100000"}),
        ("server-side error (bad parameter)", {"resource_type": "Patient", "query": "nonexistent=1"}),
    ]
    for label, args in attempts:
        out = tools.run_tool("fhir_search", args)
        shown = json.loads(out)
        summary = shown.get("error") or f"OK, returned {shown['returned']} of {shown['total']} (cap {tools.MAX_COUNT})"
        print(f"- {label:<36} -> {short(summary, 150)}")
    print("- unknown tool                        ->", short(tools.run_tool("delete_patient", {"id": "1"}), 150))
    print("- write attempt                       -> there is no tool or code path that writes; nothing to call.")


def part_d(question: str) -> None:
    section(f"D. Model-driven round trip\nQUESTION: {question}")
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}]

    reply = chat(messages, tools=tools.SCHEMAS, **OPTIONS)["message"]
    print("\n1) The model does NOT answer; it asks us to run tools:")
    print(json.dumps(reply.get("tool_calls", []), indent=2) if reply.get("tool_calls") else f"(no tool call) {reply['content']}")
    messages.append(reply)

    for call in reply.get("tool_calls", []):
        name, args = call["function"]["name"], call["function"]["arguments"]
        result = tools.run_tool(name, args)
        print(f"\n2) We run {name} and send the result back as a 'tool' message:\n{short(result, 500)}")
        messages.append({"role": "tool", "tool_name": name, "content": result})

    final = chat(messages, tools=tools.SCHEMAS, **OPTIONS)["message"]
    print("\n3) The model answers using the tool result:")
    print(final["content"].strip() or "(empty)")
    if final.get("tool_calls"):
        print("\n(the model asked for MORE tools; handling that repeatedly is the agent loop, step 7)")
        print(json.dumps(final["tool_calls"], indent=2))


if __name__ == "__main__":
    part_a()
    part_b()
    part_c()
    for q in ["How many patients are in the FHIR server?", f"What are the 3 most recent observations of patient {PID}, and what do they measure?"]:
        part_d(q)
