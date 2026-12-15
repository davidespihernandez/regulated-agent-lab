"""Tools the model can ask us to run.

A tool is two things:
  1. a *description* (name, what it does, a JSON Schema for its arguments) that we send to the model;
  2. a normal Python function that WE run when the model asks for it.

The model never executes anything. It only produces text such as
    {"name": "fhir_search", "arguments": {"resource_type": "Observation", "query": "patient=1421"}}
and our code decides whether and how to run it. That gap is where safety lives.

Safety rules for this lab (healthcare):
  - fhir_search is READ-ONLY: it can only call GET searches. There is no code path that writes.
  - Only an allowlist of resource types can be queried, and result size is capped.
  - Errors are returned to the model as text, so it can correct itself instead of crashing.
"""

import json
import re
from urllib.parse import parse_qs

from core import fhir, rag

ALLOWED_RESOURCES = ["Patient", "Observation", "Condition", "MedicationRequest", "Encounter", "Procedure"]
MAX_COUNT = 20  # most resources one search may return
MAX_RESULT_CHARS = 6000  # results go into the model's context window, so keep them small
_PARAM_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:\-]*$")
_UNSUPPORTED_PARAMS = {"_include", "_revinclude"}  # would return other resource types we do not summarise


def _error(message: str) -> str:
    return json.dumps({"error": message})


# ---------------------------------------------------------------- compact summaries
# A raw FHIR resource is verbose. Models read tokens, and tokens cost time and accuracy, so we
# return only the fields needed to answer questions.


def _display(codeable: dict | None) -> str:
    if not codeable:
        return ""
    if codeable.get("text"):
        return codeable["text"]
    coding = (codeable.get("coding") or [{}])[0]
    return coding.get("display") or coding.get("code", "")


def _quantity(q: dict) -> str:
    return f"{q['value']:.1f} {q.get('unit', '')}".strip() if "value" in q else ""


def _summ_patient(r: dict) -> dict:
    name = (r.get("name") or [{}])[0]
    return {"id": r["id"], "name": " ".join(name.get("given", []) + [name.get("family", "")]).strip(),
            "gender": r.get("gender"), "birthDate": r.get("birthDate")}


def _summ_observation(r: dict) -> dict:
    out = {"id": r["id"], "date": (r.get("effectiveDateTime") or r.get("issued") or "")[:10],
           "code": (r.get("code", {}).get("coding") or [{}])[0].get("code"), "name": _display(r.get("code"))}
    if "valueQuantity" in r:
        out["value"] = _quantity(r["valueQuantity"])
    elif "valueCodeableConcept" in r:
        out["value"] = _display(r["valueCodeableConcept"])
    elif "component" in r:  # e.g. blood pressure: systolic + diastolic
        out["value"] = "; ".join(f"{_display(c.get('code'))}: {_quantity(c.get('valueQuantity', {}))}" for c in r["component"])
    return out


def _summ_condition(r: dict) -> dict:
    return {"id": r["id"], "name": _display(r.get("code")), "status": _display(r.get("clinicalStatus")),
            "onset": (r.get("onsetDateTime") or "")[:10]}


def _summ_medication(r: dict) -> dict:
    return {"id": r["id"], "medication": _display(r.get("medicationCodeableConcept")),
            "status": r.get("status"), "date": (r.get("authoredOn") or "")[:10]}


def _summ_encounter(r: dict) -> dict:
    period = r.get("period", {})
    return {"id": r["id"], "type": _display((r.get("type") or [None])[0]), "class": r.get("class", {}).get("code"),
            "start": (period.get("start") or "")[:10], "end": (period.get("end") or "")[:10]}


def _summ_procedure(r: dict) -> dict:
    return {"id": r["id"], "name": _display(r.get("code")),
            "date": (r.get("performedDateTime") or r.get("performedPeriod", {}).get("start") or "")[:10]}


SUMMARIZERS = {"Patient": _summ_patient, "Observation": _summ_observation, "Condition": _summ_condition,
               "MedicationRequest": _summ_medication, "Encounter": _summ_encounter, "Procedure": _summ_procedure}


# ---------------------------------------------------------------- the tools themselves


def search_spec(query: str, k: int = 4) -> str:
    """Retrieve the chunks of the FHIR specification closest in meaning to `query` (RAG, step 5)."""
    hits = rag.retrieve(query, k=max(1, min(int(k), 6)))
    return "\n\n".join(f"[{i}] {h['source']}\n{h['text'][:1000]}" for i, h in enumerate(hits, 1))


def fhir_search(resource_type: str, query: str = "") -> str:
    """Read-only search on the local FHIR server. Returns total, a page of compact results, paging info."""
    if resource_type not in ALLOWED_RESOURCES:
        return _error(f"resource_type must be one of {ALLOWED_RESOURCES}, got {resource_type!r}")

    params = parse_qs(query.lstrip("?"), keep_blank_values=False)
    for name in params:
        if not _PARAM_NAME.match(name):
            return _error(f"invalid parameter name {name!r}")
        if name in _UNSUPPORTED_PARAMS:
            return _error(f"parameter {name} is not supported by this tool")

    try:
        count = int(params.get("_count", ["10"])[0])
    except ValueError:
        return _error("_count must be an integer")
    params["_count"] = [str(max(1, min(count, MAX_COUNT)))]
    params["_total"] = ["accurate"]

    bundle = fhir.search(resource_type, **params)  # GET only: fhir.search never writes
    summarise = SUMMARIZERS[resource_type]
    results = [summarise(r) for r in fhir.entries(bundle) if r.get("resourceType") == resource_type]
    reply = {"total": bundle.get("total"), "returned": len(results),
             "has_next_page": any(link.get("relation") == "next" for link in bundle.get("link", [])),
             "results": results}
    while len(json.dumps(reply)) > MAX_RESULT_CHARS and reply["results"]:  # protect the context window
        reply["results"].pop()
        reply["returned"] = len(reply["results"])
        reply["truncated"] = True
    return json.dumps(reply, ensure_ascii=False)


REGISTRY = {"search_spec": search_spec, "fhir_search": fhir_search}

# What the model sees. The descriptions are prompts: they decide whether the model picks the right tool.
SCHEMAS = [
    {"type": "function", "function": {
        "name": "search_spec",
        "description": (
            "Search the FHIR R4 specification (search syntax, search parameters, resource definitions). "
            "Use it when unsure how to build a query: sort order, paging, parameter names, date prefixes. "
            "Prefer SHORT focused queries about one topic, and call it several times if needed."),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "What to look up, e.g. 'sort search results'"},
        }, "required": ["query"]},
    }},
    {"type": "function", "function": {
        "name": "fhir_search",
        "description": (
            "Read-only search on the FHIR server holding synthetic patients. Returns the total number of "
            "matches and a compact list of results. Cannot modify data."),
        "parameters": {"type": "object", "properties": {
            "resource_type": {"type": "string", "enum": ALLOWED_RESOURCES},
            "query": {"type": "string", "description": (
                "FHIR search parameters as a URL query string without '?', e.g. "
                "'patient=<id>&_count=5'. Empty string lists the first resources.")},
        }, "required": ["resource_type"]},
    }},
]


def run_tool(name: str, arguments: dict | str) -> str:
    """Execute a tool call requested by the model. Never raises: problems come back as text."""
    fn = REGISTRY.get(name)
    if fn is None:
        return _error(f"unknown tool {name!r}; available: {sorted(REGISTRY)}")
    try:
        if isinstance(arguments, str):
            arguments = json.loads(arguments)
        return fn(**arguments)
    except (TypeError, ValueError) as e:
        return _error(f"bad arguments for {name}: {e}")
    except fhir.FhirError as e:  # the server answered with an HTTP error (400, 404...)
        return _error(str(e))
    except OSError as e:  # the server did not answer at all (down, refused, timeout)
        return _error(f"cannot reach the service behind {name}: {e}")
