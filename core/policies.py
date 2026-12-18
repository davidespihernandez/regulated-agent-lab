"""RAG over a handful of policy documents, in about 40 lines and no database.

The documents are few and short, so we keep the chunk vectors in memory: embed once when first needed,
then rank by cosine similarity. It is the same idea as core/rag.py (step 5), with the moving parts removed so
you can read all of it. A real policy library with hundreds of documents would use a vector store instead.
"""

import math
import os
import re
from functools import cache
from pathlib import Path

from core import llm

POLICY_DIR = Path(os.environ.get("LAB_POLICY_DIR", Path(__file__).resolve().parent.parent / "industries/healthcare-fhir/policies"))


def load_chunks() -> list[dict]:
    """One chunk per `## section`, prefixed with the document title so a chunk makes sense on its own."""
    chunks = []
    for path in sorted(POLICY_DIR.glob("*.md")):
        text = path.read_text()
        title = re.search(r"^# (.+)$", text, re.M).group(1)
        for part in re.split(r"^## ", text, flags=re.M)[1:]:
            heading, _, body = part.partition("\n")
            chunks.append({"source": f"{path.name} / {heading.strip()}", "text": f"{title} - {heading.strip()}\n{body.strip()}"})
    return chunks


@cache
def _index() -> tuple[list[dict], list[list[float]]]:
    chunks = load_chunks()
    vectors = llm.embed(["search_document: " + c["text"] for c in chunks])
    return chunks, vectors


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def search(query: str, k: int = 3) -> list[dict]:
    chunks, vectors = _index()
    q = llm.embed(["search_query: " + query])[0]
    ranked = sorted(zip(chunks, vectors), key=lambda cv: _cosine(q, cv[1]), reverse=True)[:k]
    return [{"source": c["source"], "text": c["text"]} for c, _ in ranked]
