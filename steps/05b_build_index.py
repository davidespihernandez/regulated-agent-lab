"""Step 5b: split the downloaded FHIR documents into chunks, embed them and store them in Chroma.

Run:   uv run python steps/05b_build_index.py
Needs: Ollama running with `nomic-embed-text` pulled. Only talks to localhost.
"""

import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import rag  # noqa: E402

SPEC_DIR = Path(__file__).resolve().parent.parent / "data" / "fhir-spec"
BASE = "https://hl7.org/fhir/R4/"


def main() -> None:
    chunks = []
    for path in sorted(SPEC_DIR.glob("*.html")):
        chunks += rag.page_chunks(path.read_text(errors="replace"), BASE + path.name)
    chunks += rag.search_parameter_chunks(SPEC_DIR / "search-parameters.json")

    print("Chunks per source:")
    for source, n in sorted(Counter(c["meta"]["source"] for c in chunks).items()):
        print(f"  {n:>5}  {source.removeprefix(BASE)}")
    sizes = [len(c["text"]) for c in chunks]
    print(f"Total {len(chunks)} chunks, average {sum(sizes) // len(sizes)} characters\n")

    start = time.perf_counter()
    stored = rag.index(chunks, progress=lambda m: print(m, end="\r"))
    print(f"\nStored {stored} chunks in {time.perf_counter() - start:.0f}s -> {rag.CHROMA_DIR}")


if __name__ == "__main__":
    main()
