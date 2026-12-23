# david-espi-fhir-agent (phase-1 spike)

A throwaway [Astro](https://astropods.com) agent with **no LLM**. Any message returns a diagnostic report:
Postgres/pgvector status, whether the HAPI FHIR sidecar is reachable, and whether `core/` was imported from
the repo root. It exists to answer infrastructure questions before the real agent is ported.

See [`docs/journey/10-astro-phase1.md`](../../docs/journey/10-astro-phase1.md) for the questions, the answers and how to run it.

```bash
ast spec validate
ast project start --background
ast chat "diag"
ast project stop
```

The Docker build context is the repository root (see `astropods.yml`), so the image can copy `core/`.
