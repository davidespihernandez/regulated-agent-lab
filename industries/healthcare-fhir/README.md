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

## Architecture (target)

```
question
   │
   ▼
agent loop (Python) ──► local LLM (Ollama)
   ├─ tool: search_spec ──► Chroma (FHIR spec chunks)       ← RAG
   └─ tool: fhir_search ──► HAPI FHIR server (Docker)       ← real API, synthetic patients
```

## Steps

Tracked in the [root README](../../README.md#steps). This file will grow with the commands and
results of each step.
