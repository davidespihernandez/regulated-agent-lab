"""Astro ingestion job: keep the pgvector table in step with the FHIR specification.

What it does, in order:
  1. download the spec pages (hl7.org, CC0) into memory: the production filesystem is read-only
  2. split them into chunks (core/rag.py, the same code the local Chroma index uses)
  3. compare each chunk's hash with what the table already holds
  4. embed ONLY the new or changed chunks (Ollama on the host) and upsert them; delete vanished ones

So the first run embeds everything and a second run embeds nothing. That is the "process that can update
the information": run it again whenever the source may have changed (trigger: startup, manual or a cron).

Env: POSTGRES_* (injected by Astro for the postgres sidecar), OLLAMA_URL (an input), SPEC_BASE_URL (optional).
"""
import os
import sys
import time
import urllib.request

from core import rag

BASE = os.environ.get("SPEC_BASE_URL", rag.SPEC_BASE)


def fetch(name: str) -> str:
    req = urllib.request.Request(BASE + name, headers={"User-Agent": "regulated-agent-lab (learning project)"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read().decode("utf-8", errors="replace")


def main() -> None:
    started = time.time()
    if not os.environ.get("POSTGRES_HOST"):
        visible = sorted(k for k in os.environ if k.startswith(("POSTGRES", "KNOWLEDGE", "ASTRO", "OLLAMA")))
        sys.exit(f"ingestion: POSTGRES_HOST is not set, so there is no store to write to. Env keys visible: {visible}")

    chunks: list[dict] = []
    print(f"ingestion: downloading {len(rag.SPEC_PAGES)} pages from {BASE}", flush=True)
    for name in rag.SPEC_PAGES:
        text = fetch(name)
        new = rag.search_parameter_chunks_from_json(text) if name.endswith(".json") else rag.page_chunks(text, BASE + name)
        chunks += new
        print(f"  {name:<26} {len(text) / 1024:>7,.0f} KB -> {len(new):>3} chunks", flush=True)

    print(f"ingestion: {len(chunks)} chunks; syncing into pgvector (embedding only what changed)", flush=True)
    result = rag.sync(chunks, progress=lambda m: print(m, flush=True))
    store = rag.vectorstore.PgVectorStore()
    print(
        f"ingestion: done in {time.time() - started:.0f}s  added={result['added']} updated={result['updated']} "
        f"unchanged={result['unchanged']} removed={result['removed']}  rows in {store.table}={store.count()}",
        flush=True,
    )


if __name__ == "__main__":
    main()
