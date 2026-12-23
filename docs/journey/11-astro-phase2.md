# Step 11 (phase 2): the real agent, running inside Astro

Phase 1 proved the platform works with a do-nothing agent. Phase 2 puts the **actual agent loop**
(`core/agent.py`, the same code steps 7-9 use) behind Astro's adapter, with the model on your Mac's Ollama,
and checks that moving it into Astro does not change the answers.

## What runs where

```
 YOUR MAC
 ┌──────────────────────────────────────────────────────────────────────────────┐
 │  Ollama (:11434)  gpt-oss:20b          HAPI FHIR container (:8080), 31 patients│
 │        ▲                                          ▲                            │
 │        │ host.docker.internal                     │ host.docker.internal       │
 │  ┌─────┴────────────────── ast project start (Docker Compose) ───────────────┐ │
 │  │                                                                           │ │
 │  │  astro-messaging ──gRPC──►  agent container                               │ │
 │  │  (chat UI :3100,            agent/main.py  →  core.agent.run()  (the loop)│ │
 │  │   `ast chat`)               tools: fhir_search                            │ │
 │  │                                                                           │ │
 │  │  fhir_vectors (postgres+pgvector)   fhir (HAPI sidecar)  ← both idle: phases 3 and 4
 │  └───────────────────────────────────────────────────────────────────────────┘ │
 │   steps/10_astro_evals.py ── `ast chat "<question>"` ──► scores the reply      │
 └──────────────────────────────────────────────────────────────────────────────┘
```

The model and the FHIR data stay on the host for now. The HAPI **sidecar** is still empty (phase 4 loads it),
so the agent points at the host's HAPI, which already has the data.

## What changed in the code

| File | Change | Why |
|---|---|---|
| `astro/david-espi-fhir-agent/agent/main.py` | An adapter whose `stream()` runs `core.agent.run` in a thread and sends the answer with `on_chunk` / `on_finish`. | The Astro contract is "receive text, send text". The loop itself is untouched. |
| `astro/.../astropods.yml` | Four `inputs`: `OLLAMA_URL`, `LAB_MODEL`, `LAB_TOOLSET`, `FHIR_URL`. | The same image can point at different models or servers without a rebuild. Local defaults use `host.docker.internal`. |
| `core/tools.py` | `rag` is imported inside `search_spec`, not at the top. New toolset `v1-data` (`fhir_search` only). | The image has no Chroma. The RAG moves to pgvector in phase 3. |
| `core/agent.py` | A system prompt for `v1-data` that does not promise a spec search. | A prompt that mentions a tool the model does not have invites hallucinated calls. |
| `steps/10_astro_evals.py` | Runs every case locally and through `ast chat`, with the same checkers. | Compare platforms with the same yardstick. |

## Results

18 cases (the 4 spec questions are skipped: they need the RAG), 3 repeats each, `gpt-oss:20b`, tools `v1-data`.

| Path | Correct | Abstained | Wrong | Weighted | Tier 1 / 2 / 3 | Avg seconds |
|---|---|---|---|---|---|---|
| Local (`core.agent.run` in-process) | 87 % | 7 % | 6 % | 81 % | 100 / 83 / 50 | 3.0 |
| **Through Astro (`ast chat`)** | 85 % | 11 % | 4 % | 79 % | 100 / 79 / 50 | 4.7 |

**Read this as "no measurable difference in quality".** 16 of 18 cases score the same. The two that differ
(`latest_obs_date`, `obs_since_date`) are the unstable ones, and the raw answers show why: **the local run is not
repeatable either.** With identical code and temperature 0, three local runs of `latest_obs_date` gave a correct
answer, a wrong one (a date from 2018) and an abstention. A 1-case gap between two noisy paths is noise.

The extra ~1.7 s per question is not pure platform overhead: it includes starting the `ast` process and the
round trip through the messaging sidecar. It is small next to model time.

Caveats: 3 repeats and 18 cases; `ast chat` returns text only, so tool-level scoring is not available here (the
tool calls are in the container logs: `ast project logs`); and these numbers are **not comparable with step 8's
89 %**, which used all 22 cases and the spec search.

## Things that bit us

- **`get_config()` must return tools as dicts**, `{"name", "description", "type"}`. Returning a list of names
  crashed `serve()` at startup with `'str' object has no attribute 'get'`. The contract is in
  `astropods_adapter_core/bridge.py`; read it before writing an adapter.
- **A container reaches the host's Ollama and HAPI through `host.docker.internal`** on Docker Desktop, even
  though Ollama listens on localhost. Verified from inside the container.
- **`ast chat` is scriptable**: off a terminal it prints only the final reply, and the conversation id goes to
  stderr. A non-zero exit code means the turn failed.
- **The agent is stateless per message.** Each `ast chat` starts a new conversation and nothing is remembered.
  Conversation memory (`options.conversation_id`) is a later step.

## Run it yourself

```bash
docker start hapi-fhir && python3 steps/04_load_fhir.py     # the host FHIR server, if it is not running
cd astro/david-espi-fhir-agent && ast project start --background
ast chat "How many patients are in the FHIR server?"
cd ../.. && uv run python steps/10_astro_evals.py --via local,astro --repeats 3
cd astro/david-espi-fhir-agent && ast project stop
```

## Next

Phase 3 replaces Chroma with the pgvector sidecar, so the spec questions work inside Astro too and the
comparison can use all 22 cases.

> **Note added in phase 3:** the standalone `hapi-fhir` container only served port 8080 while the Astro project
> was not running. Once the project's HAPI *sidecar* is up it takes that port; see `docs/12-astro-phase3.md`.
