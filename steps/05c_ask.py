"""Step 5c: ask questions with and without RAG, and see what retrieval returns.

Run:   uv run python steps/05c_ask.py ["your own question"]
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import rag  # noqa: E402
from core.llm import DEFAULT_MODEL, chat  # noqa: E402

QUESTIONS = [
    "Which search parameter filters Observations by the date of the measurement, and which comparison prefixes can I use with it?",
    "How do I get the next page of results of a FHIR search?",
    "How do I list the Observations of one patient, newest first?",
]

SYSTEM = (
    "You are a FHIR developer assistant. Answer using ONLY the context below. "
    "Cite the sources you used as [1], [2]... If the context does not contain the answer, say so."
)


def ask(question: str) -> None:
    print("\n" + "=" * 100)
    print("QUESTION:", question)

    hits = rag.retrieve(question, k=4)
    print("\n-- Retrieved chunks (distance: lower = closer in meaning) --")
    for i, h in enumerate(hits, 1):
        first_line = h["text"].split("\n")[0][:90]
        print(f"[{i}] d={h['distance']:.3f}  {h['source'].removeprefix('https://hl7.org/fhir/R4/')}  | {first_line}")

    options = {"temperature": 0, "num_predict": 400, "num_ctx": 8192}
    plain = chat([{"role": "user", "content": question}], **options)["message"]["content"]

    context = "\n\n".join(f"[{i}] ({h['source']})\n{h['text']}" for i, h in enumerate(hits, 1))
    grounded = chat(
        [{"role": "system", "content": f"{SYSTEM}\n\nCONTEXT:\n{context}"}, {"role": "user", "content": question}],
        **options,
    )["message"]["content"]

    print(f"\n-- {DEFAULT_MODEL} WITHOUT RAG --\n{plain.strip()}")
    print(f"\n-- {DEFAULT_MODEL} WITH RAG --\n{grounded.strip()}")


if __name__ == "__main__":
    for q in sys.argv[1:] or QUESTIONS:
        ask(q)
