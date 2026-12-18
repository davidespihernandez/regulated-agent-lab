"""Step 11b: does the pgvector retriever (inside Astro) return what the Chroma retriever (on the host) does?

Both stores hold the same 549 chunks, embedded by the same model, ranked by cosine distance. In theory the
top results are identical; in practice HNSW is approximate and the two were built by different code paths,
so we check instead of assuming.

For each query: top-k ids from Chroma (computed here) vs top-k ids from the agent's `retrieve:` diagnostic
(`ast chat`, which runs the real retriever inside the container). Needs `ast project start` running.
"""
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT / "astro" / "david-espi-fhir-agent"
sys.path.insert(0, str(ROOT))

from core import rag  # noqa: E402
from core.llm import embed  # noqa: E402

spec = importlib.util.spec_from_file_location("cases", ROOT / "industries" / "healthcare-fhir" / "cases.py")
cases_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cases_mod)

EXTRA = ["sort by date descending", "how many results per page", "search by patient identifier",
         "paging next link", "medication request status active"]
K = 4


def chroma_top(query: str) -> list[tuple[str, float]]:
    v = embed([rag.QUERY_PREFIX + query])[0]
    r = rag.get_collection().query(query_embeddings=[v], n_results=K)
    return list(zip(r["ids"][0], r["distances"][0]))


def pgvector_top(query: str) -> tuple[str, list[tuple[str, float]]]:
    out = subprocess.run(["ast", "chat", f"retrieve: {query}", "--non-interactive"], cwd=PROJECT,
                         capture_output=True, text=True, timeout=300, check=True).stdout.strip().splitlines()
    rows = [(i, float(d)) for i, d in (line.rsplit("\t", 1) for line in out[1:])]
    return out[0], rows


def main() -> None:
    queries = [q for q, _ in cases_mod.RETRIEVAL] + EXTRA
    same_ids = same_order = 0
    worst = 0.0
    header = ""
    for q in queries:
        c = chroma_top(q)
        header, p = pgvector_top(q)
        ids_c, ids_p = [i for i, _ in c], [i for i, _ in p]
        same_ids += set(ids_c) == set(ids_p)
        same_order += ids_c == ids_p
        if ids_c == ids_p:
            worst = max(worst, max(abs(a - b) for (_, a), (_, b) in zip(c, p)))
        print(f"{'identical' if ids_c == ids_p else ('same set ' if set(ids_c) == set(ids_p) else 'DIFFERENT')}  {q}")
        if ids_c != ids_p:
            for rank, (a, b) in enumerate(zip(ids_c, ids_p), 1):
                print(f"    #{rank}  chroma={a[-48:]:<48}  pgvector={b[-48:]}")
    print(f"\n{header}")
    print(f"top-{K} identical and in the same order: {same_order}/{len(queries)}; same set of chunks: {same_ids}/{len(queries)}")
    print(f"largest distance difference where the order matched: {worst:.5f}")


if __name__ == "__main__":
    main()
