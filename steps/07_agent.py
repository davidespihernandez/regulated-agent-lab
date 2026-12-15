"""Step 7: the agent loop.

Run from the repo root:   uv run python steps/07_agent.py
(or `python3 steps/07_agent.py` - it only needs the standard library plus chromadb for search_spec)

Needs: Ollama running with qwen3:8b + nomic-embed-text, HAPI FHIR loaded (step 4), index built (step 5).
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import agent, fhir  # noqa: E402

PID = fhir.entries(fhir.search("Patient", _count=1))[0]["id"]

QUESTIONS = [
    # 1. Needs one tool call and the data is on the server.
    "How many patients are in the FHIR server?",
    # 2. The model usually guesses the sort syntax wrong first. Watch it recover from the server error.
    f"What are the 3 most recent observations of patient {PID}, and what do they measure?",
    # 3. Not answerable with these tools: the right behaviour is to say "I don't know".
    "What is the home address of patient 999999?",
]


def main() -> None:
    for q in QUESTIONS:
        print(f"\n{'=' * 78}\nQ: {q}")
        t0 = time.time()
        r = agent.run(q)
        print(f"\n[{r.status}] {r.model_calls} model calls, {len(r.steps)} tool calls, {time.time() - t0:.1f}s")
        print(r.answer)


if __name__ == "__main__":
    main()
