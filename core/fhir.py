"""Minimal FHIR REST client (standard library only).

FHIR is a plain REST API: resources live at /<ResourceType>/<id> and are searched with
GET /<ResourceType>?<param>=<value>. Searches return a "Bundle" with the matches in `entry`.
"""

import json
import os
import urllib.error
import urllib.parse
import urllib.request



def _default_url() -> str:
    """Where is the FHIR server? Explicit FHIR_URL wins; inside an Astro project the `fhir` knowledge sidecar
    injects KNOWLEDGE_FHIR_HOST/PORT; otherwise it is the HAPI container on this machine."""
    explicit = os.environ.get("FHIR_URL")
    if explicit:
        return explicit
    host, port = os.environ.get("KNOWLEDGE_FHIR_HOST"), os.environ.get("KNOWLEDGE_FHIR_PORT", "8080")
    return f"http://{host}:{port}/fhir" if host else "http://localhost:8080/fhir"


FHIR_URL = _default_url()
FHIR_JSON = "application/fhir+json"


class FhirError(RuntimeError):
    pass


def _request(method: str, path: str, body: dict | None = None, timeout: int = 60) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        FHIR_URL + path,
        data=data,
        method=method,
        # HAPI caches identical searches for about a minute; "no-cache" makes counts reflect new data.
        headers={"Content-Type": FHIR_JSON, "Accept": FHIR_JSON, "Cache-Control": "no-cache"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        raise FhirError(f"{method} {path} -> HTTP {e.code}: {e.read()[:300].decode(errors='replace')}") from e


def search(resource_type: str, **params) -> dict:
    """GET /<resource_type>?<params> -> Bundle. Use `_count=5`, `_sort=-date`, `code=...` etc."""
    query = urllib.parse.urlencode(params, doseq=True)
    return _request("GET", f"/{resource_type}" + (f"?{query}" if query else ""))


def read(resource_type: str, resource_id: str) -> dict:
    return _request("GET", f"/{resource_type}/{resource_id}")


def count(resource_type: str, **params) -> int:
    """Number of matches, without downloading them (`_summary=count`)."""
    return search(resource_type, _summary="count", **params).get("total", 0)


def post_bundle(bundle: dict, timeout: int = 900) -> dict:
    """POST a transaction Bundle to the server root: all entries are stored atomically."""
    return _request("POST", "", body=bundle, timeout=timeout)


def entries(bundle: dict) -> list[dict]:
    """The resources inside a search Bundle."""
    return [e["resource"] for e in bundle.get("entry", [])]
