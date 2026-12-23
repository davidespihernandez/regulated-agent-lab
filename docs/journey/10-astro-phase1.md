# Step 10 (phase 1): Astro spikes, run locally

Goal: before porting the agent to [Astro](https://astropods.com) (a Postman product for building,
deploying and observing agents), answer four cheap questions with a throwaway agent that has **no LLM**.
Nothing in this phase touches the Astro cloud: everything runs in your Docker through `ast project start`.

The spike lives in [`astro/david-espi-fhir-agent/`](../../astro/david-espi-fhir-agent/). It is a do-nothing
agent that answers any message with a report of what it can see from inside its container.

## What Astro is, in one paragraph

An Astro *blueprint* is a folder with an `astropods.yml` and a Dockerfile. `ast project start` turns it into
a Docker Compose environment: your **agent** container, a **messaging** sidecar (the chat UI on
`localhost:3100` and the gRPC channel the agent talks to), and one container per **knowledge** entry
(databases or any image you name). Env vars with connection details are injected for you.

## The four questions and the answers

| # | Question | Answer |
|---|---|---|
| 1 | Does the adapter contract work with plain Python, no framework? | **Yes.** An object with `name`, `async stream(prompt, hooks, options)` and `get_config()`, passed to `serve()` from `astropods-adapter-core`. The answer is sent with `hooks.on_chunk(text)` then `hooks.on_finish()`. |
| 2 | Does the built-in `postgres` sidecar have pgvector? | **Available, not enabled.** The image is `pgvector/pgvector:pg17`, but `pg_extension` only lists `plpgsql`. The injected role (`astro`) is a superuser locally, so `CREATE EXTENSION IF NOT EXISTS vector` works and a `<=>` similarity query returns the right neighbours. Whether the *deployed* role is also a superuser is **not verified**. |
| 3 | Can the agent reach a custom container (HAPI FHIR)? | **Yes.** `knowledge: fhir: container: {image, port}` injects `KNOWLEDGE_FHIR_HOST` (a Compose hostname, `knowledge-fhir`) and `KNOWLEDGE_FHIR_PORT`; `GET /fhir/metadata` returns 200. HAPI needs about a minute to boot. |
| 4 | Can the image use the shared `core/` package, which lives outside the project folder? | **Yes**, with `build.context: ../..` (the repo root) and `dockerfile: astro/<project>/Dockerfile`. Because the context is the whole repo, a root `.dockerignore` keeps `data/`, `.venv/` and `.chroma/` out of the build. |

## Things that bit us

- **Local knowledge volumes are not namespaced per project.** The volume is called
  `knowledge-<key>-data`. Our first run used the key `db` and silently mounted the volume of an older project
  that also used `db`, which already held another database (`database "..." does not exist`). Fix: give every
  knowledge entry a key unique to the project (`fhir_vectors` here). We only read from the old volume and left
  it untouched. Check `docker volume ls` if a sidecar behaves as if it had data you never wrote.
- **Slow sidecars look like failures.** The first diagnostic ran 6 seconds after start and HAPI refused
  connections. Wait for readiness before drawing conclusions.
- `ast project stop` prints a warning about closing a "sandbox session" when your role is not Admin on the
  account. It is harmless: the containers do stop.
- The `ast` binary embeds the sidecar images (`pgvector/pgvector:pg17`, `qdrant/qdrant`, `redis:7-alpine`,
  `neo4j:5-community`). That is how we predicted the pgvector answer before running anything, and the run
  confirmed it.

## Run it yourself

```bash
cd astro/david-espi-fhir-agent
ast spec validate                 # checks astropods.yml against the schema
ast project start --background    # builds the agent, starts 4 containers (chat on :3100)
sleep 60                          # HAPI is slow to boot
ast chat "diag"                   # prints the spike report
ast project stop                  # stops the containers (volumes are kept)
```

Prerequisites: Docker, the `ast` CLI, and `ast login`. The images used are `python:3.12-slim`,
`astropods/messaging`, `pgvector/pgvector:pg17` and `hapiproject/hapi`.

## Still open (for the next phases)

- Is the deployed Postgres role allowed to `CREATE EXTENSION vector`? If not, the ingestion job or a custom
  pgvector container is needed.
- The HAPI sidecar starts empty. Phase 4 loads the Synthea bundles into it.
- Deployed behaviour of the sidecars (limits, backups, who can reach whom) is undocumented and untested.
