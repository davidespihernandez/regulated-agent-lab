# Step 12 (phase 3): RAG on pgvector, inside Astro

Until now the spec search ran on Chroma, a folder of files on the host. Inside Astro the agent has no such
folder (the production filesystem is read-only), so the index moves into the **Postgres + pgvector sidecar**,
and a separate **ingestion job** builds and refreshes it.

## The three pieces

```
 hl7.org (CC0)                      ┌──────────── ast project start ─────────────────────────┐
     │                              │                                                         │
     │ HTTP, every run              │  ingestion job  spec_sync (startup / `ast project trigger`)
     └──────────────────────────────┼─► download 10 pages ─► chunk ─► hash each chunk          │
                                    │        │ embeddings (Ollama on the host, nomic-embed-text)
                                    │        ▼   only for chunks that are new or changed     │
                                    │   fhir_vectors  (postgres + pgvector)                  │
                                    │   table fhir_spec__nomic_embed_text, 549 rows          │
                                    │        ▲                                               │
                                    │        │ cosine distance (<=>), HNSW index            │
                                    │  agent container: search_spec ─► core.rag.retrieve()   │
                                    └─────────────────────────────────────────────────────────┘
```

| Piece | Where | Role |
|---|---|---|
| `core/vectorstore.py` | shared | One interface, two backends: `ChromaStore` (host) and `PgVectorStore` (Astro). `get_store()` picks pgvector when `POSTGRES_HOST` exists. |
| `core/rag.py` | shared | Chunking and embedding (unchanged), now store-agnostic. `rag.sync()` indexes incrementally. |
| `ingestion/sync_spec.py` | Astro job | Download, chunk, compare hashes, embed the difference, upsert, delete what vanished. |

## Why the ingestion is incremental

Every chunk gets a hash of its text. A run compares the hashes with what the table holds and embeds only the
difference. We tested all three kinds of change by tampering with the table, then re-running the job:

| Table state | Job output |
|---|---|
| Fresh | `added=549 updated=0 unchanged=0 removed=0` (everything embedded) |
| Untouched | `added=0 updated=0 unchanged=549 removed=0` (nothing embedded, 8 s: just the download) |
| 3 hashes altered, 2 rows deleted, 1 foreign row inserted | `added=2 updated=3 unchanged=544 removed=1`, **5 of 549** chunks re-embedded, table back to 549 clean rows |

That is the "process that can update the information": run it again whenever the source may have changed.

## One table per embedding model

The table is named after the embedder (`fhir_spec__nomic_embed_text`). Vectors from different models live in
different spaces and must never be compared, so changing `EMBED_MODEL` creates a new empty table instead of
silently mixing them. Moving to Bedrock embeddings later means a new table and a re-ingestion.

## Does pgvector retrieve what Chroma does?

`steps/11_rag_parity.py` asks both for the top 4 chunks of 10 queries (5 from the eval set, 5 more).

| Check | Result |
|---|---|
| Same 4 chunks in the same order | **10 / 10** |
| Largest cosine-distance difference | 0.00005 |

The refactor also left the Chroma path untouched: 10 / 10 queries return exactly the same ids and distances as
before the change.

## Results: all 22 cases, local (Chroma) vs Astro (pgvector)

`gpt-oss:20b`, tools `v1` (search_spec + fhir_search), 3 repeats per case.

| Path | Correct | Abstained | **Wrong** | Weighted | Tier 1 / 2 / 3 | Avg seconds |
|---|---|---|---|---|---|---|
| Local, Chroma on the host | 95 % | 5 % | **0 %** | 92 % | 100 / 100 / 75 | 3.3 |
| **Astro, pgvector in the sidecar** | 94 % | 6 % | **0 %** | 90 % | 100 / 96 / 75 | 4.2 |

Same story as phase 2: no measurable difference. 21 of 22 cases score identically; the one that differs
(`obs_since_date`, 3/3 vs 2/3) is an abstention, not a wrong answer. Neither path produced a wrong answer.

Three caveats, in order of importance:

1. **`explain_has` now scores 3/3 on both paths, but it was 0 of 24 for every model in step 8.** We read the raw
   answers and they are genuinely correct (`_has` with the right syntax, after two `search_spec` calls). The
   retriever returns the same chunks as before, and the `v1` prompt did not change, so we cannot explain the
   difference. Treat it as an unexplained data point, not as a gain from pgvector or Astro: the local Chroma
   path gets it too.
2. `patients_with_active_meds` is 0/3 on both paths (a correct abstention each time): the tools cannot return
   patient references from MedicationRequest, a known limit of `fhir_search`.
3. The 95 % is higher than step 8's 94 % / 89 % weighted for the same model, within the noise of 3 repeats.

## The FHIR sidecar took over port 8080

The HAPI **sidecar** publishes port 8080 on the Mac while the project runs. So `localhost:8080` is the sidecar,
not the standalone `hapi-fhir` container from step 4, which cannot start while the sidecar holds the port
(`port is already allocated`). Our eval run first crashed because the sidecar was empty and we assumed the old
container was serving. Consequences:

- Both the local eval and the agent talked to the **same** HAPI (sidecar, reached as `localhost` or as
  `host.docker.internal`), so the comparison above is fair.
- The sidecar's data is **ephemeral**: stopping the project deletes it. Reload with `python3 steps/04_load_fhir.py`.
  Phase 4 replaces that manual step with an ingestion job.
- `industries/healthcare-fhir/cases.py` now fails with a clear message when the server is empty, instead of an
  `IndexError`.

## Run it yourself

```bash
cd astro/david-espi-fhir-agent
ast project start --background          # builds both images; the ingestion job runs once at start
ast project trigger spec_sync           # run it again: expect unchanged=549
python3 ../../steps/04_load_fhir.py     # the FHIR sidecar starts empty
cd ../.. && uv run python steps/11_rag_parity.py
uv run python steps/10_astro_evals.py --via local,astro --toolset v1 --repeats 3
```

## Open questions

- Is the deployed Postgres role allowed to `CREATE EXTENSION vector`? Locally it is a superuser and the job
  creates the extension itself.
- Deployed ingestion needs a cron (`ast deploy --schedule spec_sync="..."`) and a reachable embedder: Ollama
  on a Mac is not reachable from Astro's cloud, so a deployed agent needs Bedrock (or similar) embeddings.

> **Resolved in phase 4:** the sidecar is now loaded by an ingestion job, so the standalone `hapi-fhir` container is no
> longer needed while the Astro project runs. See [docs/13-astro-phase4.md](13-astro-phase4.md).
