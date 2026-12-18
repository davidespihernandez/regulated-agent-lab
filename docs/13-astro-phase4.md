# Step 13: Astro phase 4, the FHIR sidecar fills itself

Phase 3 left an awkward detail: the HAPI FHIR sidecar starts **empty** every time `ast project start` runs, and I had
to load patients into it by hand (`python3 steps/04_load_fhir.py`). Phase 4 removes that manual step with a second
ingestion job, and makes the agent find the server by itself.

## What changed

```
 ast project start
   ├─ knowledge-fhir        (HAPI, empty, no volume)          ← boots in about a minute
   ├─ knowledge-fhir_vectors (Postgres + pgvector)
   ├─ ingestion: spec_sync  (phase 3)  FHIR spec ─► embeddings ─► pgvector
   ├─ ingestion: fhir_load  (NEW)      sample bundles ─► HAPI
   └─ agent                  tools ─► http://knowledge-fhir:8080/fhir   (no manual URL any more)
```

| Piece | What it does |
|---|---|
| `steps/12_make_fhir_sample.py` | Cuts a small sample out of the 140 MB Synthea output and writes it, gzipped, to `industries/healthcare-fhir/sample/`. |
| `industries/healthcare-fhir/sample/` | 2 reference bundles (hospitals, practitioners) + 12 adult patients, **2.1 MB** in total. Committed, because it is synthetic. |
| `ingestion/load_fhir.py` + `Dockerfile.fhir` | The job. Waits for HAPI (up to 300 s), skips if the server already has patients, otherwise POSTs the bundles in order. Standard library only. |
| `core/fhir.py` | The server URL is now resolved as: `FHIR_URL` if set, else `KNOWLEDGE_FHIR_HOST`/`PORT` (Astro injects them), else `localhost:8080`. |
| `astropods.yml` | New `fhir_load` job (`trigger: startup`). The `FHIR_URL` input now defaults to empty, i.e. "use the sidecar". |
| `.dockerignore` | Lets `industries/healthcare-fhir/sample/` into the build context; everything else under `industries/` stays out. |

### Why a sample, and why these 12 patients

The full Synthea output is 140 MB (two patients alone are 35 MB and 23 MB). That does not belong in a public repo or
in an image. The agent and the evals do not care how many patients exist: every expected answer is computed from
whatever the server holds. The rule is simple and deterministic, so anyone can regenerate the same sample:

- adults (born 2005 or earlier), because the smallest bundles are all children with almost no medication history;
- at least one **active** `MedicationRequest` and at least 3 body-weight observations (several cases need both);
- the 12 smallest files that satisfy the above.

`MANIFEST.json` in that folder records the rule and per-patient counts.

### The job is idempotent, on purpose

Synthea bundles use fresh `urn:uuid` ids, so loading them twice **duplicates** every patient. The job therefore
checks `Patient` count first. We saw it work both ways:

- fresh start: 12 patients, 445 encounters, 374 conditions, 2,366 observations, 196 medication requests;
- `ast project trigger fhir_load` on a running project: `server already has 12 patients, nothing to do`.

## What we verified

| Question | Answer |
|---|---|
| Do ingestion jobs receive the sidecar variables? | **Yes.** The job logged `['KNOWLEDGE_FHIR_HOST', 'KNOWLEDGE_FHIR_PORT']` (names only, never values). |
| Does the agent really use the sidecar? | **Yes.** `ast chat "diag"` reports `tools query http://knowledge-fhir:8080/fhir; Patients there: 12`. |
| Does it still answer real questions? | `ast chat "How many patients are on the FHIR server?"` -> 12, from a `fhir_search` call. |
| Is the standalone `hapi-fhir` container still needed? | **No**, and it cannot run alongside the project anyway (both want port 8080). |

## Evals: same 22 cases, both paths, `gpt-oss:20b`, 3 repeats

"local" = the loop on the host with Chroma; "astro" = the loop in the container with pgvector. Both query the same
12-patient server (the sidecar, published on host port 8080).

| Path | Correct | Abstain | **Wrong** | Weighted | Tier 1 / 2 / 3 | Avg s |
|---|---|---|---|---|---|---|
| local (Chroma) | 92 % | 8 % | **0 %** | 89 % | 100 / 92 / 75 | 3.2 |
| Astro (pgvector) | 92 % | 8 % | **0 %** | 89 % | 100 / 92 / 75 | 4.9 |

Per case, the two paths agree on **22 of 22**. 61 runs correct and 5 abstained on each path, none wrong.

The five abstentions deserve a look at the raw answers:

- `patients_with_active_meds` (0/3, both paths): the model says the search results "do not include the patient
  reference" and abstains. Same behaviour as phase 3, and a correct abstention rather than a guess.
- `obs_since_date` (1/3, both paths): the server returns **zero** observations after 2020-01-01 for the first
  patient. One run answers "0" (correct); two abstain with "the server returned no matching results... I cannot
  confirm". That is over-cautious: an empty result *is* an answer. It comes from the rule "abstain unless verified"
  meeting a legitimately empty search. It is a prompt problem, not a data or platform one, and we leave it as the
  baseline instead of tuning the prompt towards this case.

## Caveats

- **Small sample, small differences.** 22 cases, 3 repeats, temperature 0: treat any difference under a few points
  as noise. What this step shows is parity, not a ranking.
- **A different dataset from steps 8-12.** Those used 31 patients; this uses 12. Numbers are not comparable across
  the two, only between the two paths *within* this step.
- **The sidecar is ephemeral.** Stopping the project discards the data; the next `start` reloads it (about 1-2
  minutes, mostly HAPI booting). That is what we want for a demo, and it would not be for a real clinical store.
- **`ast project logs fhir_load` printed nothing** after the job had finished and its container was gone. The job's
  output is only visible while it runs (or through `ast project trigger fhir_load`).

## Reproduce it

```bash
# (once) generate the committed sample from your local Synthea output
python3 steps/12_make_fhir_sample.py

cd astro/david-espi-fhir-agent
ast project start -b            # builds both jobs; HAPI takes about a minute
ast chat "diag"                 # tools query http://knowledge-fhir:8080/fhir; Patients there: 12
ast chat "How many patients are on the FHIR server?"

# evals (from the repo root): the host path reads the same sidecar through localhost:8080
.venv/bin/python steps/10_astro_evals.py --via local,astro --toolset v1 --repeats 3
ast project stop
```

Remember to stop a standalone `hapi-fhir` container first if you ever start it again: the sidecar publishes the same
host port (8080).
