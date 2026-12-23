# The journey: how this lab was built, step by step

This is the **history**, kept so nothing is lost: 30 steps in the order they happened, each with its own
document, its measurements and its mistakes. You do not need it to use the lab. Read the
[root README](../../README.md) for what the lab is and the
[healthcare README](../../industries/healthcare-fhir/README.md) for the results; come here when you want to
know *why* something is the way it is.

The design changed along the way, and the later steps correct earlier ones. Each document says so where it
matters (look for "Update" notes).

## The four phases

| Phase | Steps | What happened |
|---|---|---|
| **1. One local agent** | 1-9 | Ollama, a FHIR server with synthetic patients, RAG over the FHIR specification, tools, an agent loop in plain Python, an evaluation harness, 13 models compared, tools served over MCP. |
| **2. The agent inside Astro** | 10-13 | The same agent behind Astro's adapter, with Postgres+pgvector and HAPI as sidecars and an ingestion job. Same answers as outside Astro. |
| **3. Several agents over Kafka** | 14-21 | A coordinator and two specialists talking only through Redpanda. The first design leaked data; each fix moved a rule from a prompt into code (policy step, role as a parameter, role table, small-count suppression). |
| **4. That architecture inside Astro** | 22-28 | One blueprint with the coordinator as the agent and Redpanda and the specialists as custom containers. Memory, measurements inside vs outside Astro, and two more fixes found by reading the answers. |

## All steps

| # | Step | Notes |
|---|---|---|
| 1 | Install tools and start Ollama | [docs/01-ollama.md](01-ollama.md) |
| 2 | Repository skeleton: `core/`, `steps/`, `docs/`, `industries/` | |
| 3 | "Hello, LLM": call a local model, see tokens and speed | [docs/03-hello-llm.md](03-hello-llm.md), `python3 steps/03_hello_llm.py` |
| 4 | Local FHIR server with synthetic patients | [docs/04-fhir-server.md](04-fhir-server.md), `python3 steps/04_load_fhir.py` |
| 5 | RAG over the FHIR specification | [docs/05-rag.md](05-rag.md), `steps/05a`-`05c` |
| 6 | Tools: the model asks, our code runs (read-only FHIR search + spec search) | [docs/06-tools.md](06-tools.md), `steps/06_tools.py` |
| 7 | The agent loop: decide, call a tool, observe, repeat, or abstain | [docs/07-agent-loop.md](07-agent-loop.md), `core/agent.py`, `steps/07_agent.py` |
| 8 | Evals and model comparison (correct / abstained / WRONG, retrieval measured separately) | [docs/08-evals.md](08-evals.md), `core/evals.py`, `steps/08_evals.py` |
| 9 | MCP: the tools as a separate server, hand-written, same evals over MCP | [docs/09-mcp.md](09-mcp.md), `core/mcp_server.py`, `core/mcp_toolbox.py`, `steps/09_mcp.py` |
| 10 | Astro, phase 1: local spikes (plain-Python adapter, postgres+pgvector sidecar, HAPI sidecar, shared `core/` in the build) | [docs/10-astro-phase1.md](10-astro-phase1.md), `astro/david-espi-fhir-agent/` |
| 11 | Astro, phase 2: the real agent loop behind the Astro adapter, local vs Astro evals (same model, same checkers) | [docs/11-astro-phase2.md](11-astro-phase2.md), `astro/david-espi-fhir-agent/agent/main.py`, `steps/10_astro_evals.py` |
| 12 | Astro, phase 3: RAG on the pgvector sidecar, incremental ingestion job, Chroma-vs-pgvector parity, 22-case evals | [docs/12-astro-phase3.md](12-astro-phase3.md), `core/vectorstore.py`, `astro/david-espi-fhir-agent/ingestion/`, `steps/11_rag_parity.py` |
| 13 | Astro, phase 4: the HAPI sidecar is filled by an ingestion job from a committed 12-patient sample; the agent finds it through `KNOWLEDGE_FHIR_*` | [docs/13-astro-phase4.md](13-astro-phase4.md), `astro/david-espi-fhir-agent/ingestion/load_fhir.py`, `steps/12_make_fhir_sample.py`, `industries/healthcare-fhir/sample/` |
| 14 | Kafka (Redpanda): a coordinator plus a `data` and a `policy` specialist that only talk through topics: parallel and chained steps, a policy gate, a traced question | [docs/14-kafka-agents.md](14-kafka-agents.md), `steps/14_kafka_agents.py`, `core/bus/`, `core/policies.py`, `industries/healthcare-fhir/policies/` |
| 15 | The same 22 cases through the bus vs the direct loop: similar accuracy, about 2x the time and calls, and a new failure mode (the planner rewrites the question) | [docs/15-bus-evals.md](15-bus-evals.md), `steps/15_bus_evals.py` |
| 16 | User-level questions with policy: single agent vs bus. The bus leaked medications to the front desk 3/3 because the planner skipped the policy step | [docs/16-user-level-cases.md](16-user-level-cases.md), `industries/healthcare-fhir/cases_agents.py` |
| 17 | A mandatory, code-level policy step before any data is read: closes the front-desk leak (0/3 to 3/3), but costs about 2.5x the time, over-refuses when no role is given, and still shows withheld counts | [docs/17-policy-first.md](17-policy-first.md), `core/bus/coordinator.py` |
| 18 | The "fewer than 10" rule enforced in code where tool output reaches the model, with the role as a parameter: withheld numbers shown 7/12 -> 0/20 runs. One rule only | [docs/18-small-cell-suppression.md](18-small-cell-suppression.md), `core/disclosure.py` |
| 19 | The role as a parameter, also told to the policy step: spoofing blocked 10/10, role-less front desk and billing leak 0/20. A single agent with the same tool layer then beats the bus on these cases (99 % vs 83 %) | [docs/19-authenticated-role.md](19-authenticated-role.md), `core/roles.py` |
| 20 | A time budget around every model call, and one model per job in the bus. `gemma4:26b` as coordinator looked better (89 % vs 83 %, not established); as policy model it abstained and the gate let a spoofed request through 3/3; for data it gave confident wrong counts | [docs/20](20-models-per-role.md) |
| 21 | The role access matrix as a table in code, checked before any tool touches the server. The spoofed request that leaked 3/3 with a weaker policy model now leaks 0/3; denial cases show no leaks in 45 runs. Over-refusals and one unexplained evaluation-vs-hand discrepancy remain | [docs/21](21-role-table-in-code.md) |
| 22 | Spike: can the bus live in one Astro blueprint? One agent per blueprint, but Redpanda and a long-running worker can be custom containers of the same blueprint and exchange messages. Gotchas: `environment` ignored locally, only the agent gets `KNOWLEDGE_*` | [docs/22](22-bus-in-astro-spike.md) |
| 23 | Conversation memory in Astro: the platform stores the chat, the agent receives only the current message; `supports_history` is a resync channel (Astro sent history in 0 of 5 messages, including after a restart), so the agent keeps its own memory | [docs/23](23-conversation-history.md) |
| 24 | The multi-agent bus as one Astro blueprint (delivery 1): coordinator as the agent, Redpanda and both specialists as custom containers, answers asked by hand match the server. Custom containers receive no platform variables, so the data specialist has no spec search. One unexplained 375 s vs 240 s timeout | [docs/24](24-bus-in-astro.md) |
| 25 | The bus inside Astro, measured: same 19 cases on the same 31 patients, 72 % correct outside vs 70 % inside, medians 5.8 s vs 5.6 s, so Astro changes neither accuracy nor typical latency. Both miscount the same two data questions (answer 8 where the server says 9). | [docs/25](25-bus-in-astro-measured.md) |
| 26 | A server that ignores what it does not understand: HAPI silently drops invented `_` parameters, so `_age=gt65` returned the total of all women. Tool-level validation and a clearer error take the 19 cases from 72 % to 89 % correct. | [docs/26](26-silent-ignore-fix.md) |
| 27 | The clinician who was refused a count: the cause was an unscoped sentence in my own synthetic policy, not the code. Scoping it to researchers and external release fixes it, and a new untuned case (6 patients) passes 3/3. Includes a checker false negative ("Nine patients"). | [docs/27](27-clinician-counts.md) |
| 28 | The bus inside Astro again with the fixes: 70 % -> 88 % correct, 19 of 20 cases identical to outside Astro. One side effect of scoping the count rule: with no role, `born_before_1960` was withheld 2 of 3 times. | [docs/28](28-astro-remeasured.md) |
| 29 | Optional (not started): Fern-generated MCP from an OpenAPI facade, Bedrock comparison, Postman | _coming_ |
| 29 | Spike: the coordinator can keep its conversation memory in Astro's Postgres sidecar (it receives `POSTGRES_*`, can write, and the data survives a restart and `ast project stop`). Local only; the memory code still uses SQLite | [29](29-memory-postgres-spike.md) |
| 30 | The coordinator's memory moves to Astro's Postgres: after stopping and starting the whole project, the follow-up "and how many of those are female?" is answered correctly (1) with Postgres, and fails with SQLite (`0 earlier turn(s) loaded`). Adds `forget` and `purge` | [30](30-memory-in-postgres.md) |
