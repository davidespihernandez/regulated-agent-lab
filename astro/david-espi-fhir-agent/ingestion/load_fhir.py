"""Ingestion job: fill the HAPI FHIR sidecar with the committed synthetic sample.

The sidecar starts EMPTY and keeps nothing across restarts (no volume), so this job runs at every start:
  1. wait until HAPI answers (it takes about a minute to boot);
  2. if the server already has patients, do nothing (Synthea bundles use fresh ids, so loading twice duplicates);
  3. otherwise POST the bundles in order: hospitals and practitioners first (patients reference them).

Standard library only: it reuses core/fhir.py, so it talks to the server exactly like the agent's tools do.
"""

import gzip
import json
import os
import sys
import time
import urllib.error
from pathlib import Path

from core import fhir

SAMPLE = Path(os.environ.get("SAMPLE_DIR", Path(__file__).resolve().parent.parent / "sample"))
WAIT_S = int(os.environ.get("FHIR_WAIT_S", "300"))
RESOURCES = ["Patient", "Encounter", "Condition", "Observation", "MedicationRequest", "Procedure"]


def wait_for_server() -> None:
    deadline = time.time() + WAIT_S
    last = ""
    while time.time() < deadline:
        try:
            fhir._request("GET", "/metadata")
            return
        except (urllib.error.URLError, OSError, fhir.FhirError) as e:
            last = str(e)[:100]
            time.sleep(3)
    sys.exit(f"ingestion: FHIR server at {fhir.FHIR_URL} not ready after {WAIT_S}s ({last})")


def main() -> None:
    # Variable NAMES only (never values): shows which sidecar variables Astro injected into this job.
    print("ingestion: injected KNOWLEDGE_* variables:", sorted(k for k in os.environ if k.startswith("KNOWLEDGE_")))
    print(f"ingestion: FHIR server = {fhir.FHIR_URL}")
    wait_for_server()

    have = fhir.count("Patient")
    if have:
        print(f"ingestion: server already has {have} patients, nothing to do")
        return

    files = sorted(SAMPLE.glob("*.json.gz"))
    if not files:
        sys.exit(f"ingestion: no sample bundles in {SAMPLE}")
    start = time.time()
    for i, path in enumerate(files, 1):
        bundle = json.loads(gzip.decompress(path.read_bytes()))
        t = time.time()
        fhir.post_bundle(bundle)
        print(f"ingestion: [{i}/{len(files)}] {path.name[:40]:<40} {len(bundle['entry']):>5} resources {time.time() - t:5.1f}s", flush=True)

    counts = {rt: fhir.count(rt) for rt in RESOURCES}
    print(f"ingestion: done in {time.time() - start:.0f}s  " + "  ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
