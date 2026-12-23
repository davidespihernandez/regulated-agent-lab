# regulated-agent-lab

A hands-on learning lab for building **AI agents that run entirely on your own machine**, aimed at
regulated industries (healthcare, banking) where data cannot be sent to a third-party model API.

Each industry folder is a small, complete example: a **RAG** pipeline (retrieval over public
documents), **tools** (calls to a real local API), an **agent loop** written in plain Python, and an
**evaluation harness** that compares several open-weight LLMs on the same task so you can answer:
*which local model is good enough for this use case?*

The goal is educational. Every step explains **what** we do and **why**, and every step can be
reproduced from this repository.

**How to read this repository.** It has two halves:

1. **Steps 1-13: one agent, many models.** Build a single agent (RAG + tools), compare 13 local models on the
   same questions, serve the tools over MCP, and run the agent inside [Astro](https://astropods.com).
   The results table below is this half.
2. **Steps 14-28: several agents, and who is allowed to see what.** Split the agent into a coordinator and two
   specialists that talk through Kafka (Redpanda), add privacy policy and roles, and measure what each safety
   layer really prevents. See [What the second half taught us](#what-the-second-half-taught-us).

Every step also states its limits (sample sizes, what was not verified); read those before quoting a number.

## Principles

- **Local first.** Everything runs on a laptop: models (Ollama), vector store (Chroma), APIs (Docker).
- **Synthetic or public data only.** No real patient or customer data, ever.
- **Plain Python, no agent framework.** You see every piece of the loop. Frameworks come later, if at all.
- **Measure, don't guess.** Questions with known answers; models are compared with numbers.

## Results at a glance: which local model works best?

Task: the healthcare FHIR assistant (see [industries/healthcare-fhir](industries/healthcare-fhir/README.md)).
The agent must answer 22 questions about 31 synthetic patients by combining **RAG** (FHIR specification),
**tools** (a read-only FHIR search) and **abstention** (say `I DON'T KNOW` instead of guessing).
Every model gets the same prompt, the same tools and the same questions, at temperature 0.

| # | model / tools | runs | **weighted** | correct | abstained | **WRONG** | tier 1 | tier 2 | tier 3 | s / run | tokens / run |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `gpt-oss:20b/v1+mcp` | 66 | **92 %** | 95 % | 3 % | 2 % | 100 % | 100 % | 75 % | 3.8 | 3,293 |
| 2 | `gpt-oss:20b/v1` | 66 | **89 %** | 94 % | 2 % | 5 % | 100 % | 100 % | 67 % | 3.3 | 3,125 |
| 3 | `gpt-oss:20b/v2` | 66 | **80 %** | 86 % | 6 % | 8 % | 100 % | 83 % | 58 % | 3.6 | 3,789 |
| 4 | `gpt-oss:20b/v1+think` | 22 | **79 %** | 86 % | 9 % | 5 % | 100 % | 88 % | 50 % | 6.6 | 5,412 |
| 5 | `gemma4:26b/v1` | 66 | **79 %** | 86 % | 5 % | 9 % | 100 % | 88 % | 50 % | 2.0 | 4,784 |
| 6 | `qwen3:30b/v1` | 22 | **71 %** | 77 % | 18 % | 5 % | 90 % | 75 % | 50 % | 30.3 | 5,363 |
| 7 | `mistral-small3.2/v1` | 66 | **54 %** | 67 % | 27 % | 6 % | 90 % | 71 % | 0 % | 4.8 | 1,782 |
| 8 | `glm-4.7-flash/v1` | 66 | **54 %** | 67 % | 24 % | 9 % | 93 % | 62 % | 8 % | 6.0 | 9,527 |
| 9 | `qwen3:8b/v2` | 66 | **42 %** | 59 % | 17 % | 24 % | 100 % | 38 % | 0 % | 3.0 | 4,269 |
| 10 | `nemotron-3-nano/v1` | 22 | **39 %** | 55 % | 32 % | 14 % | 90 % | 38 % | 0 % | 5.5 | 10,487 |
| 11 | `qwen3:8b/v1` | 66 | **30 %** | 44 % | 39 % | 17 % | 80 % | 21 % | 0 % | 4.0 | 6,373 |
| 12 | `granite4/v1` | 66 | **29 %** | 41 % | 0 % | 59 % | 70 % | 25 % | 0 % | 1.8 | 2,806 |
| 13 | `deepseek-r1:14b/v1` | 22 | **5 %** | 9 % | 5 % | 86 % | 20 % | 0 % | 0 % | 136.6 | 895 |

Measured on an Apple M5 Pro, 48 GB, 4-bit quantised models served by Ollama. The table is generated
from the saved results with `python3 steps/08b_leaderboard.py <results.json>`.
**One card per model** (size, architecture, licence, what it is good for, the problems we hit) is in
[docs/models.md](docs/models.md).

### How to read it

- **Weighted** is the headline number: tier 1 questions are worth 1 point, tier 2 worth 2, tier 3 worth 3.
  Tier 1 = a single lookup or count; tier 2 = combine data and conventions (latest value, right code,
  date filters); tier 3 = multi-step questions that need the spec *and* the server.
- **WRONG is the column to fear.** `abstained` means the agent said it did not know (safe, but unhelpful).
  `WRONG` means it answered confidently and incorrectly, which is the dangerous failure in healthcare or
  banking. A model with 94 % correct and 5 % wrong is not comparable to one with 59 % and 24 %.
- **`v1` / `v2` are two toolsets.** `v1` = `search_spec` + `fhir_search`. `v2` adds `fhir_read`,
  `lookup_code` and clearer error messages. Same model, different tools.
- **`runs`** = 22 questions × 3 repeats (1 repeat for the slow or late-added ones: `qwen3:30b`, `nemotron-3-nano`, `deepseek-r1:14b` and the `+think` run). At temperature 0 repeats
  are nearly identical, so treat this as ~22 observations per model: enough to see *kinds* of failure,
  not to rank models that differ by a few points.

### What we learned

1. **The model mattered far more than the tools.** `gpt-oss:20b` with the original tools solves two thirds
   of the hardest tier; `qwen3:8b` solves none of it, even with better tools.
2. **Size is not the story; fit is.** `gemma4:26b` (79 %) and `gpt-oss:20b` (89 %) are both mixture-of-experts
   models with few active parameters, and they are the two fastest capable models (2-3 s per run). `qwen3:30b`, three times
   the size of `qwen3:8b`, scores 71 % against its 30 %, but takes 30 s per run because it thinks at length.
3. **Look at WRONG, not only at correct.** `mistral-small3.2` is the most cautious (it abstains in 27 % of
   runs) and wrong only 6 % of the time, but solves no tier 3 question. `gemma4:26b` is more capable and
   wrong 9 % of the time: in Spanish it reported a body weight of 93.1 kg, where the server's latest
   value is 90.9 kg, with full confidence. For a regulated setting, the choice depends on which error you
   can afford.
4. **More tools can hurt.** Adding tools helped the weak model (30 % to 42 %) but slightly lowered the
   strong one (89 % to 80 %), and made `qwen3:8b` more confidently wrong. Add tools only when a
   measurement says you need them.
5. **A capability badge is a claim, not a measurement.** `deepseek-r1` is listed with *tools* support in
   Ollama, yet it never called a tool in 22 runs and in direct probes; it answered from memory.
6. **Some questions fail for almost every model.** `explain_has` was answered correctly in 3 of 31 runs, all by
   `gpt-oss:20b`: once with reasoning on and twice with the tools served over MCP (which did not change
   anything else of substance, see step 9, so treat it as noise around a hard question). The usual wrong
   answer is `_include` or `_revinclude` where the correct parameter is `_has`, stated with confidence.
   *Update (step 12):* in a later run `gpt-oss:20b` answered it correctly 6 of 6 times (3 on Chroma, 3 on pgvector
   inside Astro), with the raw answers checked and the retriever unchanged. We cannot explain the difference from
   step 8, which is a reminder that 3 repeats of a hard question measure little.
7. **"I cannot see it" can turn into "it does not exist".** The agent's tools cannot read allergies. Asked
   about a penicillin allergy, `glm-4.7-flash` answered wrongly 3 times out of 3, `granite4` 3 of 3,
   `qwen3:8b` 1 of 3 and `deepseek-r1:14b` once, saying nothing relevant was documented. The better models
   abstained. Keep a case like this in any clinical eval.
   - **A small model can mix up patients.** Asked for the address of the non-existent patient 999999,
     `granite4` (3.4B parameters) sent a malformed search, got the whole patient list back, and presented the
     first patient as patient 999999. It never abstained in 66 runs.
8. **The test harness can be the bug.** We hit six harness problems: five scorer bugs (refusals, the
   abstention marker, curly apostrophes, truncated answers, and look-alike characters such as the
   non-breaking hyphen `granite4` uses in dates) and `qwen3:30b` writing its reasoning into the answer despite
   `think=false`. Details in [docs/08-evals.md](docs/08-evals.md). Read raw answers before trusting a number.
9. **MCP is plumbing, not magic.** Serving the same tools from an MCP server gave `gpt-oss:20b` 92 % against
   89 % locally, identical on 20 of 22 questions, at about +0.2 s and +5 % tokens per answer. The two
   questions that differ move in opposite directions, so we read it as no difference. Small changes in how a
   tool is described to the model (key order, a `default`, the wording of an error) can still shift a
   model's behaviour. See [docs/09-mcp.md](docs/09-mcp.md).

**Current recommendation:** `gpt-oss:20b` with the `v1` tools as the default (best accuracy, few wrong
answers, fast). `gemma4:26b` is the closest alternative and the fastest, with slightly more wrong answers.
`mistral-small3.2` if you prefer an agent that abstains over one that guesses. `qwen3:8b` is the small-model
reference. Not `deepseek-r1:14b` for tool-calling agents in this setup.

### Reproduce or add a model

```bash
ollama pull <model>                                                   # you choose; sizes vary a lot
uv run python steps/08_evals.py --models gpt-oss:20b,<model> --tools v1 --repeats 3
python3 steps/08b_leaderboard.py data/results/<the-new-file>.json     # Markdown table to paste above
```

Models that are not installed are skipped, so the command is safe to re-run. Results are stored under
`data/results/` (git-ignored). Candidates not tested yet are listed in
[docs/08-evals.md](docs/08-evals.md#models-to-try-next).

**Caveats:** one small domain, 22 questions, synthetic data, English questions, a checker that is
deliberately strict on numbers but lenient on wording. These numbers say which model suits *this* agent
on *this* laptop; they are not a general ranking of the models.

## What the second half taught us

Steps 14-28 ask a different question: not "which model?" but **"where do you put the rule that must not fail?"**
All numbers are `gpt-oss:20b`, 3-5 repetitions, synthetic data and synthetic policies, so they show *kinds* of
failure, not a ranking.

| Lesson | Evidence |
|---|---|
| **Splitting into agents did not make answers better.** It cost about 2x the time and calls, and added a failure mode: the planner can rewrite the question. What it buys is separation of permissions and an audit trail. | [15](docs/15-bus-evals.md), [19](docs/19-authenticated-role.md) |
| **A rule the model must decide to apply will fail.** With realistic questions the bus showed medications to the front desk 3 times out of 3, because the planner skipped the policy step. | [16](docs/16-user-level-cases.md) |
| **Put the hard rules in code, where the data reaches the model.** A role table checked before every tool call and a "fewer than 10" suppression in the tool output removed the leaks that prompts did not, with both policy models tried (`gpt-oss:20b`, `gemma4:26b`). | [18](docs/18-small-cell-suppression.md), [21](docs/21-role-table-in-code.md) |
| **The role must be data, not words.** If it comes from the user's sentence, "I am a clinician" works as a password. It is a parameter here; in a real system it must come from authentication. | [19](docs/19-authenticated-role.md) |
| **"I don't know" from a model must not open a gate.** A policy model that abstained let a spoofed request through. Unknown means closed. | [20](docs/20-models-per-role.md) |
| **A server may accept what it does not understand.** HAPI silently ignored an invented `_age` parameter and returned the unfiltered total, a plausible wrong number with no error. Validating parameters in the tool took one battery from 72 % to 89 %. | [26](docs/26-silent-ignore-fix.md) |
| **Sometimes the bug is your own document.** A clinician was refused a count because an unscoped sentence in the synthetic policy said so. | [27](docs/27-clinician-counts.md) |
| **Astro runs this architecture locally, with caveats.** One agent per blueprint; Redpanda and the specialists are custom containers; the platform stores chats but does not give the agent its history. Inside Astro the same battery scored within noise of running outside it. | [22](docs/22-bus-in-astro-spike.md), [23](docs/23-conversation-history.md), [24](docs/24-bus-in-astro.md), [25](docs/25-bus-in-astro-measured.md), [28](docs/28-astro-remeasured.md) |

**Not done yet:** nothing here has been deployed to a cloud (Astro cloud, Bedrock), so cost, observability and
how the platform treats worker containers are unverified. The role is not an authenticated identity. The
policies are invented for the lab and are not any real organisation's.

## Repository layout

```
core/                      shared building blocks (LLM client, RAG, agent loop, MCP server and client, eval harness)
core/bus/                  the multi-agent part: Kafka client, coordinator, specialists
core/{roles,access,disclosure}.py   the safety layers that live in code (role names, role-to-resource table, small counts)
steps/                     runnable scripts, one per learning step (08b builds the results table)
docs/                      step-by-step notes explaining each concept (docs/models.md: one card per model)
astro/                     Astro blueprints: david-espi-fhir-agent (steps 10-13), -bus-spike (22), -fhir-bus (24-28)
industries/
  healthcare-fhir/         FHIR developer assistant: cases, synthetic policies, a committed 12-patient sample
```

Planned next: `industries/banking-compliance/` (API compliance reviewer).

## Prerequisites

| Tool | Why | Install (macOS) |
|---|---|---|
| [Ollama](https://ollama.com) | Runs open-weight LLMs locally and serves an HTTP API | `brew install ollama` |
| [uv](https://docs.astral.sh/uv/) | Fast Python environment and dependency manager | `brew install uv` |
| Docker | Runs the local FHIR server, Redpanda and the Astro containers | Docker Desktop |
| Java 21 | Only to generate the synthetic patients with Synthea (step 4) | `brew install openjdk@21` |
| Redpanda (Docker) | Kafka-compatible broker for the multi-agent steps (14+) | command in [docs/14](docs/14-kafka-agents.md) |
| `ast` CLI | Astro: build and run blueprints locally (steps 10-13, 22-28). Local runs need no login; deploying does | see [docs/10](docs/10-astro-phase1.md) |

Start the Ollama server (keeps running in the background):

```bash
brew services start ollama
curl http://localhost:11434/api/version   # should print a version
```

Install the Python dependencies (from step 5 on) and run scripts through `uv`:

```bash
uv sync
uv run python steps/05c_ask.py
```

Hardware used while writing this lab: Apple Silicon, 48 GB unified memory. Models up to ~30B
parameters (4-bit quantised) fit comfortably; with 16 GB stick to 7-8B models.

## Steps

| # | Step | Notes |
|---|---|---|
| 1 | Install tools and start Ollama | [docs/01-ollama.md](docs/01-ollama.md) |
| 2 | Repository skeleton: `core/`, `steps/`, `docs/`, `industries/` | |
| 3 | "Hello, LLM": call a local model, see tokens and speed | [docs/03-hello-llm.md](docs/03-hello-llm.md), `python3 steps/03_hello_llm.py` |
| 4 | Local FHIR server with synthetic patients | [docs/04-fhir-server.md](docs/04-fhir-server.md), `python3 steps/04_load_fhir.py` |
| 5 | RAG over the FHIR specification | [docs/05-rag.md](docs/05-rag.md), `steps/05a`-`05c` |
| 6 | Tools: the model asks, our code runs (read-only FHIR search + spec search) | [docs/06-tools.md](docs/06-tools.md), `steps/06_tools.py` |
| 7 | The agent loop: decide, call a tool, observe, repeat, or abstain | [docs/07-agent-loop.md](docs/07-agent-loop.md), `core/agent.py`, `steps/07_agent.py` |
| 8 | Evals and model comparison (correct / abstained / WRONG, retrieval measured separately) | [docs/08-evals.md](docs/08-evals.md), `core/evals.py`, `steps/08_evals.py` |
| 9 | MCP: the tools as a separate server, hand-written, same evals over MCP | [docs/09-mcp.md](docs/09-mcp.md), `core/mcp_server.py`, `core/mcp_toolbox.py`, `steps/09_mcp.py` |
| 10 | Astro, phase 1: local spikes (plain-Python adapter, postgres+pgvector sidecar, HAPI sidecar, shared `core/` in the build) | [docs/10-astro-phase1.md](docs/10-astro-phase1.md), `astro/david-espi-fhir-agent/` |
| 11 | Astro, phase 2: the real agent loop behind the Astro adapter, local vs Astro evals (same model, same checkers) | [docs/11-astro-phase2.md](docs/11-astro-phase2.md), `astro/david-espi-fhir-agent/agent/main.py`, `steps/10_astro_evals.py` |
| 12 | Astro, phase 3: RAG on the pgvector sidecar, incremental ingestion job, Chroma-vs-pgvector parity, 22-case evals | [docs/12-astro-phase3.md](docs/12-astro-phase3.md), `core/vectorstore.py`, `astro/david-espi-fhir-agent/ingestion/`, `steps/11_rag_parity.py` |
| 13 | Astro, phase 4: the HAPI sidecar is filled by an ingestion job from a committed 12-patient sample; the agent finds it through `KNOWLEDGE_FHIR_*` | [docs/13-astro-phase4.md](docs/13-astro-phase4.md), `astro/david-espi-fhir-agent/ingestion/load_fhir.py`, `steps/12_make_fhir_sample.py`, `industries/healthcare-fhir/sample/` |
| 14 | Kafka (Redpanda): a coordinator plus a `data` and a `policy` specialist that only talk through topics: parallel and chained steps, a policy gate, a traced question | [docs/14-kafka-agents.md](docs/14-kafka-agents.md), `steps/14_kafka_agents.py`, `core/bus/`, `core/policies.py`, `industries/healthcare-fhir/policies/` |
| 15 | The same 22 cases through the bus vs the direct loop: similar accuracy, about 2x the time and calls, and a new failure mode (the planner rewrites the question) | [docs/15-bus-evals.md](docs/15-bus-evals.md), `steps/15_bus_evals.py` |
| 16 | User-level questions with policy: single agent vs bus. The bus leaked medications to the front desk 3/3 because the planner skipped the policy step | [docs/16-user-level-cases.md](docs/16-user-level-cases.md), `industries/healthcare-fhir/cases_agents.py` |
| 17 | A mandatory, code-level policy step before any data is read: closes the front-desk leak (0/3 to 3/3), but costs about 2.5x the time, over-refuses when no role is given, and still shows withheld counts | [docs/17-policy-first.md](docs/17-policy-first.md), `core/bus/coordinator.py` |
| 18 | The "fewer than 10" rule enforced in code where tool output reaches the model, with the role as a parameter: withheld numbers shown 7/12 -> 0/20 runs. One rule only | [docs/18-small-cell-suppression.md](docs/18-small-cell-suppression.md), `core/disclosure.py` |
| 19 | The role as a parameter, also told to the policy step: spoofing blocked 10/10, role-less front desk and billing leak 0/20. A single agent with the same tool layer then beats the bus on these cases (99 % vs 83 %) | [docs/19-authenticated-role.md](docs/19-authenticated-role.md), `core/roles.py` |
| 20 | A time budget around every model call, and one model per job in the bus. `gemma4:26b` as coordinator looked better (89 % vs 83 %, not established); as policy model it abstained and the gate let a spoofed request through 3/3; for data it gave confident wrong counts | [docs/20](docs/20-models-per-role.md) |
| 21 | The role access matrix as a table in code, checked before any tool touches the server. The spoofed request that leaked 3/3 with a weaker policy model now leaks 0/3; denial cases show no leaks in 45 runs. Over-refusals and one unexplained evaluation-vs-hand discrepancy remain | [docs/21](docs/21-role-table-in-code.md) |
| 22 | Spike: can the bus live in one Astro blueprint? One agent per blueprint, but Redpanda and a long-running worker can be custom containers of the same blueprint and exchange messages. Gotchas: `environment` ignored locally, only the agent gets `KNOWLEDGE_*` | [docs/22](docs/22-bus-in-astro-spike.md) |
| 23 | Conversation memory in Astro: the platform stores the chat, the agent receives only the current message; `supports_history` is a resync channel (Astro sent history in 0 of 5 messages, including after a restart), so the agent keeps its own memory | [docs/23](docs/23-conversation-history.md) |
| 24 | The multi-agent bus as one Astro blueprint (delivery 1): coordinator as the agent, Redpanda and both specialists as custom containers, answers asked by hand match the server. Custom containers receive no platform variables, so the data specialist has no spec search. One unexplained 375 s vs 240 s timeout | [docs/24](docs/24-bus-in-astro.md) |
| 25 | The bus inside Astro, measured: same 19 cases on the same 31 patients, 72 % correct outside vs 70 % inside, medians 5.8 s vs 5.6 s, so Astro changes neither accuracy nor typical latency. Both miscount the same two data questions (answer 8 where the server says 9). | [docs/25](docs/25-bus-in-astro-measured.md) |
| 26 | A server that ignores what it does not understand: HAPI silently drops invented `_` parameters, so `_age=gt65` returned the total of all women. Tool-level validation and a clearer error take the 19 cases from 72 % to 89 % correct. | [docs/26](docs/26-silent-ignore-fix.md) |
| 27 | The clinician who was refused a count: the cause was an unscoped sentence in my own synthetic policy, not the code. Scoping it to researchers and external release fixes it, and a new untuned case (6 patients) passes 3/3. Includes a checker false negative ("Nine patients"). | [docs/27](docs/27-clinician-counts.md) |
| 28 | The bus inside Astro again with the fixes: 70 % -> 88 % correct, 19 of 20 cases identical to outside Astro. One side effect of scoping the count rule: with no role, `born_before_1960` was withheld 2 of 3 times. | [docs/28](docs/28-astro-remeasured.md) |
| 29 | Optional (not started): Fern-generated MCP from an OpenAPI facade, Bedrock comparison, Postman | _coming_ |

See [industries/healthcare-fhir/README.md](industries/healthcare-fhir/README.md) for the first example.
