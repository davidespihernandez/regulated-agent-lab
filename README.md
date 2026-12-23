# regulated-agent-lab

A hands-on lab for building **a team of AI agents that talk to each other, remember the conversation and respect
who is allowed to see what**, running on your own machine with open-weight models. The worked example is
healthcare (FHIR, synthetic patients); banking is next.

It is a learning repository: every design decision comes with the measurement that justified it, and every
claim says what was *not* verified.

## Why it exists

In healthcare and banking, prompts and data often cannot go to a third-party model API, and "the model decided
not to share it" is not a security control. The lab explores two questions with numbers:

1. **Which local model is good enough for an agent that uses RAG and tools?** (13 models compared.)
2. **Where do you put the rule that must not fail?** Splitting an agent into several did not make answers
   better; the value was in separating permissions, keeping an audit trail, and moving the hard rules out of
   prompts and into code.

## The architecture

```
 user (chat: `ast chat`, or the Astro web chat)
   │  message + user_id + conversation_id
   ▼
┌───────────────────────────── one Astro blueprint ─────────────────────────────┐
│  COORDINATOR  (the blueprint's agent, plain Python)                           │
│    1. policy step, always first, with the user's own words                    │
│    2. plan, then send tasks   ──────────────┐                                 │
│    3. merge the answers, keep the memory     │                                 │
│                                              ▼                                 │
│                         REDPANDA (Kafka-compatible): topics tasks.*, results │
│                              │                          │                      │
│                              ▼                          ▼                      │
│                      POLICY specialist          DATA specialist                │
│                      reads policy documents     calls the FHIR server          │
│                      (cannot read patients)     through two code checks:       │
│                                                 role table, small-count rule   │
│                                                           │                    │
│                                                           ▼                    │
│                                                   HAPI FHIR server             │
│                                                   (synthetic patients)         │
└────────────────────────────────────────────────────────────────────────────────┘
   models: local Ollama today  (Amazon Bedrock is the planned cloud option)
```

What each piece is for:

| Piece | Role |
|---|---|
| **Coordinator** | The only agent that talks to the user. Owns the conversation memory. Runs the policy step before any data is read. |
| **Specialists** (`policy`, `data`) | Separate processes with separate permissions. They never call each other: they only read and write Kafka topics, so every message is an audit record. |
| **Redpanda** | The message bus. Topics `tasks.policy`, `tasks.data`, `results`. |
| **Role table and small-count rule** | Plain code checked on every tool call. The model cannot talk its way around them. |
| **Astro** | Packages the coordinator, the broker and the specialists as one blueprint, and gives chat, build and local run. |

### Where it runs

| Mode | Status |
|---|---|
| **Plain Python on your machine** (Ollama + Docker) | Works. Steps and measurements in the [journey](docs/journey/README.md). |
| **Astro, local** (`ast project start`, same blueprint, no login needed) | Works. Measured against the plain-Python run: within noise. |
| **Astro cloud** (deployed, with Bedrock models) | **Not done.** Nothing has been deployed. Cost, observability and how the platform runs worker containers are unverified. |

## What we found

All on `gpt-oss:20b`, synthetic data, synthetic policies, 3-5 repetitions: they show *kinds* of failure, not a
ranking. Full tables and caveats are in the [healthcare README](industries/healthcare-fhir/README.md).

- **The model matters more than the tools.** `gpt-oss:20b` scored 89 % (weighted) on 22 questions; the worst of
  13 models answered wrongly with confidence in 86 % of runs. Look at the *wrong* column, not only the correct one.
- **A rule the model must choose to apply will fail.** With realistic questions the multi-agent version showed
  medications to the front desk 3 times out of 3.
- **Hard rules belong in code.** A role-to-resource table and a "fewer than 10" suppression in the tool layer
  closed those leaks with both policy models tried.
- **The role must be data, not words.** If it comes from the user's sentence, "I am a clinician" is a password.
- **A server can accept what it does not understand.** HAPI ignored an invented `_age` parameter and returned an
  unfiltered, plausible, wrong number. Validating it in the tool lifted one battery from 72 % to 89 %.
- **Astro runs this locally.** One agent per blueprint; broker and specialists are custom containers; the
  platform stores the chat but does not hand the agent its history, so the coordinator keeps it in Astro's
  Postgres sidecar, and a follow-up still works after the whole project is stopped and started.

## Status

| Done | Next |
|---|---|
| Local agent with RAG, tools and MCP; 13 models compared | **Deploy to the Astro cloud with Bedrock models**: cost, traces, behaviour of worker containers, and whether the cloud Postgres behaves like the local one |
| Coordinator + two specialists over Kafka, in Astro locally, **with conversation memory in Astro's Postgres** (survives stopping the whole project) | Automatic retention (`purge` exists, nothing calls it) and summaries for long conversations |
| Role table, small-count rule and policy step in code | Authenticated role (today a parameter) and removing direct identifiers for researchers |
| Evaluation harness with 20 user-level cases | A second industry (banking), and Fern/Postman integration |

## Quick start

Needs Docker, [Ollama](https://ollama.com), [uv](https://docs.astral.sh/uv/) and the Astro CLI (`ast`, see [step 10](docs/journey/10-astro-phase1.md) for what it needs). Java 21 is
only needed to regenerate the synthetic patients. Apple Silicon with 48 GB was used; with 16 GB use smaller models.

```bash
brew install ollama uv && brew services start ollama
ollama pull gpt-oss:20b && ollama pull nomic-embed-text
uv sync

# The multi-agent system as one Astro blueprint, locally (Docker). The ingestion job loads a 12-patient sample.
cd astro/david-espi-fhir-bus          # rename the david-espi- prefix to your own in astropods.yml
ast project start -b              # -b = run in the background; add --rebuild to force a fresh build
ast chat "How many encounters started in 2023?"
ast project stop
```

Other ways in:
- **Plain Python, no Astro:** [docs/journey/14-kafka-agents.md](docs/journey/14-kafka-agents.md#run-it-by-hand)
  (Redpanda, two specialists, a trace of every message).
- **One agent, any model:** `uv run python steps/07_agent.py`, then
  [docs/journey/08-evals.md](docs/journey/08-evals.md) to compare models.
- **Regenerate the 31 patients:** [docs/journey/04-fhir-server.md](docs/journey/04-fhir-server.md).

## Where to read next

| If you want | Read |
|---|---|
| The use case, results, model comparison and what each safety layer showed | [industries/healthcare-fhir/README.md](industries/healthcare-fhir/README.md) |
| One card per model: size, licence, what it is good for, the problems we hit | [docs/models.md](docs/models.md) |
| The history: 30 steps, how the design changed, every measurement and mistake | [docs/journey/README.md](docs/journey/README.md) |

## Repository layout

```
core/                 shared building blocks: LLM client, RAG, agent loop, MCP server and client, eval harness
core/bus/             the multi-agent part: Kafka client, coordinator, specialists, memory
core/{roles,access,disclosure}.py   the safety layers that live in code
steps/                runnable scripts, one per step of the journey
astro/                Astro blueprints (david-espi-fhir-bus is the current one)
industries/
  healthcare-fhir/    use case, cases, synthetic policies, committed 12-patient sample, results
docs/
  models.md           model cards
  journey/            the step-by-step history
```

## Principles

- **Local first.** Models (Ollama), vector store, APIs and broker all run on a laptop.
- **Synthetic or public data only.** No real patient or customer data, ever. The policies are invented for the lab.
- **Plain Python, no agent framework.** You see every piece of the loop.
- **Measure, don't guess.** Questions with known answers; models and designs are compared with numbers, and
  every result lists what it does not show.
