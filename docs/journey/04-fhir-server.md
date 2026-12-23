# Step 4: A local FHIR server with synthetic patients

Goal: have a **real FHIR API** running on the laptop, filled with realistic but fake patients, so the
agent has something to query and we can check its answers against the truth.

Code: [`core/fhir.py`](../../core/fhir.py) (tiny FHIR client) and
[`steps/04_load_fhir.py`](../../steps/04_load_fhir.py) (loader + exploration).

## FHIR in five minutes

FHIR (Fast Healthcare Interoperability Resources) is the standard REST/JSON API for clinical data.

- Everything is a **resource** with a type and an id: `Patient`, `Encounter` (a visit), `Condition`
  (a diagnosis), `Observation` (a lab result or vital sign), `MedicationRequest`, `Procedure`...
- Read one: `GET /Patient/123`.
- Search many: `GET /Observation?patient=123&_sort=-date&_count=3`. Searches return a **Bundle**
  (a list wrapper) whose `entry` array holds the matching resources.
- Resources point to each other with references (`"subject": {"reference": "Patient/123"}`).
- Codes come from terminologies such as LOINC (lab tests) and SNOMED CT (diagnoses).

This is exactly why it is a good agent use case: the rules for building a correct query live in the
specification, and the data lives behind an API.

## The three pieces

| Piece | What | Why |
|---|---|---|
| **HAPI FHIR** (Docker) | Open-source reference FHIR server | A real server, same API a hospital system exposes |
| **Synthea** (Java) | Generates fake patients with full medical histories | No privacy risk, and realistic enough to query |
| **Loader script** | Posts Synthea's JSON files into HAPI | Reproducible: delete and reload any time |

## Reproduce it

1. Java 21 (Synthea needs it):

   ```bash
   brew install openjdk@21
   echo 'export PATH="$(brew --prefix openjdk@21)/bin:$PATH"' >> ~/.zshrc   # then open a new terminal
   java -version
   ```

2. FHIR server:

   ```bash
   docker pull hapiproject/hapi:latest
   docker run -d --name hapi-fhir -p 8080:8080 hapiproject/hapi:latest
   curl -s http://localhost:8080/fhir/metadata | head -c 200     # CapabilityStatement = it works
   ```

3. Synthetic patients (fixed seed `-s 42` so everyone gets the same ones):

   ```bash
   mkdir -p data/synthea && cd data/synthea
   curl -L -O https://github.com/synthetichealth/synthea/releases/download/master-branch-latest/synthea-with-dependencies.jar
   java -jar synthea-with-dependencies.jar -p 25 -s 42 Massachusetts
   cd ../..
   ```

   `-p 25` asks for 25 living patients; Synthea also writes the patients who died along the way, so
   the output has a few more files. `data/` is git-ignored.

4. Load and explore:

   ```bash
   python3 steps/04_load_fhir.py
   ```

   The Synthea output contains two special bundles (`hospitalInformation*`, `practitionerInformation*`).
   Patient bundles reference those organisations and doctors, so the loader posts them **first**.
   Each file is a FHIR **transaction** Bundle: the server stores all of its entries atomically.

## What you should see

Loading takes about a minute (one patient has ~13,000 resources and takes ~10 s). Then:

```
Patient                 31
Encounter             2478
Condition             1026
Observation          17553
MedicationRequest     1792
Procedure             5090
```

followed by three patients, the active conditions of the first one (e.g. *Asthma*, *Essential
hypertension*) and their latest observations. Your counts match because Synthea runs with a fixed
seed, but the Synthea jar is "latest", so small differences are possible.

## A bug worth remembering: the search cache

The first version of the loader printed `Patient 0` even though patients existed. The reason: HAPI
**caches the result of identical searches for about a minute**. The script asked "how many
patients?" before loading (answer: 0) and asked again a few seconds later, receiving the cached 0.
The fix is to send `Cache-Control: no-cache` on reads (see `core/fhir.py`). Lesson for agents: when a
tool returns a surprising answer, suspect the system behind it before suspecting the model.

## Start over

The default HAPI image uses an **in-memory** H2 database (`jdbc:h2:mem`), with no volume. The data
disappears whenever the container stops, not only when it is removed: a Docker Desktop update or
restart is enough. If `Patient` suddenly counts 0, just start the container and reload (about a
minute):

```bash
docker start hapi-fhir        # or recreate it as below
python3 steps/04_load_fhir.py
```

To recreate it from scratch:

```bash
docker rm -f hapi-fhir
docker run -d --name hapi-fhir -p 8080:8080 hapiproject/hapi:latest
python3 steps/04_load_fhir.py
```

Running the loader twice adds the patients twice; that is why the script skips the load when
patients already exist (override with `--force`).
