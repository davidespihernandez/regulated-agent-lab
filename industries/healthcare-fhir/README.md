# Healthcare: FHIR developer assistant

## What we build

An assistant for developers who integrate with healthcare systems through **FHIR**, the standard
REST API for clinical data (patients, observations, medications...). Given a question such as
*"What were this patient's latest lab results?"* the assistant:

1. **Retrieves** the relevant parts of the FHIR specification (RAG) so its answer is grounded in the
   standard instead of its memory.
2. **Calls a real FHIR server** (running locally) through tools, builds the right query and returns
   the actual data.
3. **Cites** the spec sections it used.

## Why this use case

- FHIR documentation is public, large and precise: a good RAG corpus with no copyright or privacy issues.
- The data is **synthetic** ([Synthea](https://github.com/synthetichealth/synthea) generates realistic
  but fake patients), so we can freely experiment.
- Answers are **verifiable**: a query either returns the expected resource or it does not. That makes
  an objective model comparison possible.
- It is realistic: healthcare organisations often cannot send clinical data to an external LLM API,
  which is exactly why local models matter.

## Scope and safety

This is a **developer tool for learning**. It does not give medical advice and must never be
pointed at real patient data.

## Architecture

Two shapes, built in this order. Both are local; the second also runs as one Astro blueprint.

**1. One agent (steps 3-13)**

```
question
   │
   ▼
agent loop (Python) ──► local LLM (Ollama)
   ├─ tool: search_spec ──► Chroma or pgvector (FHIR spec chunks)   ← RAG
   └─ tool: fhir_search ──► HAPI FHIR server (Docker)               ← real API, synthetic patients
```

**2. Coordinator and specialists over Kafka (steps 14-28)**

```
question + role (a parameter, not words)
   │
   ▼
coordinator ── policy step (mandatory) ──► policy specialist ──► policy documents (synthetic)
   │  then, if allowed
   ▼
data specialist ──► fhir_search ──► [role table: which resources?] ──► [small-count rule] ──► HAPI
   │
   └── all messages travel through Redpanda topics (tasks.*, results): that is the audit trail
```

The two bracketed checks are plain code, not prompts: see [step 18](../../docs/18-small-cell-suppression.md)
and [step 21](../../docs/21-role-table-in-code.md). The policy documents live in `policies/` and are
**invented for this lab**; they are not any real organisation's policy.

## What is in this folder

| Path | What |
|---|---|
| `cases.py` | the 22 single-agent questions with known answers (steps 8-13) |
| `cases_agents.py` | user-level questions with roles, policy and chained steps (steps 16-28); expected answers are computed live from the server |
| `policies/` | seven short synthetic policy documents the policy specialist reads |
| `sample/` | a committed 12-patient sample so the Astro ingestion job needs no Java |

## Steps

Tracked in the [root README](../../README.md#steps), with the lessons in
[what the second half taught us](../../README.md#what-the-second-half-taught-us).
