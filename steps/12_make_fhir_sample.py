"""Step 13: cut a small, committed sample out of the 140 MB Synthea output.

Why: the Astro HAPI sidecar starts empty every time the project starts, so something has to load it. Shipping the
full 31 patients (140 MB) inside a Docker image and a public repo is a bad idea; a hand-picked sample of ~12 adults
(about 1 MB compressed) is not. The agent and the evals do not care how many patients there are: every expected
answer is computed from whatever the server holds.

The selection rule is deliberately boring and deterministic (so anyone can regenerate the same sample):
  - adults (born 2005 or earlier) so conditions, medications and weights are realistic;
  - at least one ACTIVE MedicationRequest and at least 3 body-weight observations (cases need both);
  - the smallest 12 by file size that satisfy the above, to keep the image light.

Hospital and practitioner bundles are always included: patient bundles reference them and HAPI rejects dangling
references, which is why step 4 loads them first.

Run from the repo root (needs data/synthea/output/fhir, see docs/journey/04-fhir-server.md):
    python3 steps/12_make_fhir_sample.py
"""

import gzip
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "synthea" / "output" / "fhir"
OUT = ROOT / "industries" / "healthcare-fhir" / "sample"
N_PATIENTS = 12
WEIGHT_LOINC = "29463-7"


def profile(path: Path) -> dict | None:
    """Return a few facts about a patient bundle, or None if it is not a patient bundle."""
    bundle = json.loads(path.read_text())
    patient = next((e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Patient"), None)
    if patient is None:
        return None
    counts = Counter(e["resource"]["resourceType"] for e in bundle["entry"])
    weights = sum(
        1 for e in bundle["entry"]
        if e["resource"]["resourceType"] == "Observation"
        and e["resource"]["code"]["coding"][0].get("code") == WEIGHT_LOINC
    )
    active_meds = sum(
        1 for e in bundle["entry"]
        if e["resource"]["resourceType"] == "MedicationRequest" and e["resource"].get("status") == "active"
    )
    return {
        "file": path.name,
        "bytes": path.stat().st_size,
        "born": int(patient["birthDate"][:4]),
        "weights": weights,
        "active_meds": active_meds,
        "resources": sum(counts.values()),
    }


def main() -> None:
    if not SRC.exists():
        sys.exit(f"No Synthea output at {SRC}. See docs/journey/04-fhir-server.md.")

    infos = sorted(SRC.glob("hospitalInformation*.json")) + sorted(SRC.glob("practitionerInformation*.json"))
    candidates = []
    for path in sorted(SRC.glob("*.json")):
        if path in infos:
            continue
        info = profile(path)
        if info and info["born"] <= 2005 and info["active_meds"] >= 1 and info["weights"] >= 3:
            candidates.append(info)
    candidates.sort(key=lambda i: (i["bytes"], i["file"]))
    chosen = candidates[:N_PATIENTS]
    if len(chosen) < N_PATIENTS:
        sys.exit(f"Only {len(chosen)} patients match the rule, expected {N_PATIENTS}.")

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    # Numbered prefix = load order (infos first). mtime=0 makes the .gz bytes reproducible.
    files = infos + [SRC / c["file"] for c in chosen]
    total_raw = total_gz = 0
    for i, path in enumerate(files):
        raw = path.read_bytes()
        gz = gzip.compress(raw, compresslevel=9, mtime=0)
        # Synthea names files after the (synthetic) patient; keep that, it is public test data.
        (OUT / f"{i:02d}_{path.name}.gz").write_bytes(gz)
        total_raw += len(raw)
        total_gz += len(gz)

    manifest = {
        "rule": "born <= 2005, >= 1 active MedicationRequest, >= 3 body-weight Observations, smallest 12 by size",
        "source": "Synthea (https://github.com/synthetichealth/synthea), seed 42, Massachusetts",
        "patients": [{k: c[k] for k in ("born", "weights", "active_meds", "resources")} for c in chosen],
    }
    (OUT / "MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n")

    print(f"{len(chosen)} patients + {len(infos)} reference bundles -> {OUT.relative_to(ROOT)}")
    print(f"raw {total_raw / 1e6:.1f} MB  ->  gzip {total_gz / 1e6:.2f} MB")
    for c in chosen:
        print(f"  born {c['born']}  resources={c['resources']:>5}  weights={c['weights']:>2}  active_meds={c['active_meds']}")


if __name__ == "__main__":
    main()
