"""Step 4: load the synthetic patients into the local FHIR server and explore them.

Prerequisites (see docs/journey/04-fhir-server.md):
  - HAPI FHIR running at http://localhost:8080/fhir
  - Synthea output in data/synthea/output/fhir

Run from the repo root:   python3 steps/04_load_fhir.py [--limit N]
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import fhir  # noqa: E402

SYNTHEA_DIR = Path(__file__).resolve().parent.parent / "data" / "synthea" / "output" / "fhir"
RESOURCES = ["Patient", "Encounter", "Condition", "Observation", "MedicationRequest", "Procedure"]


def ordered_files(limit: int | None) -> list[Path]:
    # Patient bundles reference hospitals and practitioners, so those bundles must be loaded first.
    infos = sorted(SYNTHEA_DIR.glob("hospitalInformation*.json")) + sorted(SYNTHEA_DIR.glob("practitionerInformation*.json"))
    patients = sorted(p for p in SYNTHEA_DIR.glob("*.json") if p not in infos)
    return infos + (patients[:limit] if limit else patients)


def load(files: list[Path]) -> None:
    for i, path in enumerate(files, 1):
        bundle = json.loads(path.read_text())
        start = time.perf_counter()
        fhir.post_bundle(bundle)
        print(f"[{i}/{len(files)}] {path.name[:48]:<48} {len(bundle['entry']):>5} resources  {time.perf_counter() - start:5.1f}s", flush=True)


def explore() -> None:
    print("\n=== What is in the server now ===")
    for rt in RESOURCES:
        print(f"{rt:<18}{fhir.count(rt):>8}")

    print("\n=== Three patients ===")
    for p in fhir.entries(fhir.search("Patient", _count=3)):
        name = p["name"][0]
        print(f"id={p['id']}  {' '.join(name['given'])} {name['family']}  born {p['birthDate']}  {p['gender']}")

    first = fhir.entries(fhir.search("Patient", _count=1))[0]["id"]
    print(f"\n=== Active conditions of patient {first} ===")
    for c in fhir.entries(fhir.search("Condition", patient=first, **{"clinical-status": "active"}, _count=5)):
        print("-", c["code"]["text"] if "text" in c["code"] else c["code"]["coding"][0]["display"])

    print(f"\n=== Last 3 observations of patient {first} (newest first) ===")
    for o in fhir.entries(fhir.search("Observation", patient=first, _sort="-date", _count=3)):
        value = o.get("valueQuantity")
        shown = f"{value['value']:.1f} {value.get('unit', '')}" if value else "(no single value)"
        print(f"- {o['effectiveDateTime'][:10]}  {o['code']['coding'][0]['display']}: {shown}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, help="load only the first N patients")
    ap.add_argument("--force", action="store_true", help="load even if the server already has patients")
    args = ap.parse_args()

    if not SYNTHEA_DIR.exists():
        sys.exit(f"No Synthea output at {SYNTHEA_DIR}. See docs/journey/04-fhir-server.md.")
    if fhir.count("Patient") and not args.force:
        print("The server already has patients, skipping the load (use --force to load again, it duplicates data).")
    else:
        load(ordered_files(args.limit))
    explore()
