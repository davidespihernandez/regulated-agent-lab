"""Step 5a: download the FHIR R4 pages we will index (the specification is CC0 licensed).

Run:   uv run python steps/05a_download_spec.py
Files go to data/fhir-spec/ (git-ignored).

Behind a corporate/credential proxy that breaks TLS (HTTPS_PROXY, SSL_CERT_FILE...), run it as:
   env -u HTTPS_PROXY -u SSL_CERT_FILE -u REQUESTS_CA_BUNDLE uv run python steps/05a_download_spec.py
"""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.rag import SPEC_BASE as BASE, SPEC_PAGES as PAGES  # noqa: E402  (shared with the Astro ingestion job)

DEST = Path(__file__).resolve().parent.parent / "data" / "fhir-spec"


def main() -> None:
    DEST.mkdir(parents=True, exist_ok=True)
    for name in PAGES:
        target = DEST / name
        if target.exists():
            print(f"skip   {name} (already downloaded)")
            continue
        # We shell out to curl on purpose: the python.org build of Python does not use the operating
        # system's certificate store, so urllib fails with CERTIFICATE_VERIFY_FAILED on many machines,
        # while curl just works. (Alternatives: run "Install Certificates.command" or use `truststore`.)
        part = target.with_suffix(target.suffix + ".part")
        subprocess.run(
            ["curl", "-fsSL", "--max-time", "120", "-A", "regulated-agent-lab (learning project)", "-o", str(part), BASE + name],
            check=True,
        )
        part.rename(target)  # only a complete download gets its final name
        print(f"got    {name}  {target.stat().st_size / 1024:,.0f} KB")


if __name__ == "__main__":
    main()
