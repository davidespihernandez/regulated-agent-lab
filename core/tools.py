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

from core import fhir

ALLOWED_RESOURCES = ["Patient", "Observation", "Condition", "MedicationRequest", "Encounter", "Procedure"]
MAX_COUNT = 20  # most resources one search may return
MAX_RESULT_CHARS = 6000  # results go into the model's context window, so keep them small
_PARAM_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:\-]*$")
_UNSUPPORTED_PARAMS = {"_include", "_revinclude"}  # would return other resource types we do not summarise
# FHIR R4 "special" search parameters (the ones that start with "_"). HAPI silently IGNORES an unknown "_xyz"
# parameter (for example the invented "_age=gt65") and returns the unfiltered total, which looks like a real
# answer. So the tool allows only the ones that exist, and tells the model when it made one up.
_KNOWN_SPECIAL_PARAMS = {
    "_id", "_lastUpdated", "_tag", "_profile", "_security", "_source", "_text", "_content", "_list", "_has",
    "_type", "_count", "_sort", "_total", "_summary", "_elements", "_contained", "_containedType",
    "_offset", "_page", "_format", "_pretty", "_query", "_filter",
}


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
    # Imported here, not at the top: the Astro image has no Chroma (the index moves to pgvector in phase 3),
    # and the data-only toolset never calls this function.
    from core import rag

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
        if name.startswith("_") and name not in _KNOWN_SPECIAL_PARAMS | _UNSUPPORTED_PARAMS:
            return _error(f"{name} is not a FHIR search parameter, so the server would ignore it and return an "
                          "unfiltered total. Filter on a real field instead, for example birthdate=lt1961-01-01 "
                          "for an age cut-off.")
        if name in _UNSUPPORTED_PARAMS:
            return _error(f"parameter {name} is not supported by this tool")

    try:
        count = int(params.get("_count", ["10"])[0])
    except ValueError:
        return _error("_count must be an integer")
    params["_count"] = [str(max(1, min(count, MAX_COUNT)))]
    params["_total"] = ["accurate"]

    try:
        bundle = fhir.search(resource_type, **params)  # GET only: fhir.search never writes
    except fhir.FhirError as e:
        # HAPI answers an unknown parameter with a very long list of valid ones; the model reads that as "the
        # server cannot do this". Names are case-sensitive in FHIR (birthdate, not birthDate), so say so plainly.
        m = re.search(r'Unknown search parameter \\?"([^"\\]+)\\?"', str(e))
        if m:
            bad = m.group(1)
            return _error(f"{bad!r} is not a search parameter of {resource_type}. FHIR parameter names are "
                          f"case-sensitive and mostly lowercase: try {bad.lower()!r}. Filtering on the server "
                          "works, so do not count the rows yourself.")
        raise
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


def run_tool(name: str, arguments: dict | str, registry: dict | None = None) -> str:
    """Execute a tool call requested by the model. Never raises: problems come back as text."""
    registry = REGISTRY if registry is None else registry
    fn = registry.get(name)
    if fn is None:
        return _error(f"unknown tool {name!r}; available: {sorted(registry)}")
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


# ======================================================================================================
# Toolset v2 (step 8 experiment). v1 above is untouched so the two can be compared on the same cases.
# The changes are generic tool-design improvements, none of them mentions an evaluation case:
#   1. error messages that name the mistake (the model put the resource type inside `query`)
#   2. fhir_read: read one resource by id, as any FHIR client can
#   3. lookup_code: resolve a clinical term to the codes this server actually uses (a terminology service)
# ======================================================================================================

_ID = re.compile(r"^[A-Za-z0-9\-.]{1,64}$")
_CODEABLE = {"Observation": "code", "Condition": "code", "Procedure": "code",
             "MedicationRequest": "medicationCodeableConcept"}


def fhir_search_v2(resource_type: str, query: str = "") -> str:
    """Same search as v1, but a malformed query gets an error that explains what to change."""
    q = (query or "").strip()
    if "?" in q or q.split("=", 1)[0] in ALLOWED_RESOURCES or "/" in q.split("=", 1)[0]:
        return _error("query must contain only search parameters like 'name=value&name2=value2'. "
                      "Do not include the resource type, a path or '?' in it: the resource type goes in "
                      "the resource_type argument.")
    return fhir_search(resource_type, query)


def fhir_read(resource_type: str, id: str) -> str:
    """Read one resource by its id (GET /<type>/<id>) and return the same compact summary."""
    if resource_type not in ALLOWED_RESOURCES:
        return _error(f"resource_type must be one of {ALLOWED_RESOURCES}, got {resource_type!r}")
    if not _ID.match(str(id)):
        return _error("id must be a plain FHIR id such as '1421'")
    resource = fhir.read(resource_type, str(id))
    return json.dumps(SUMMARIZERS[resource_type](resource), ensure_ascii=False)


def lookup_code(term: str, resource_type: str = "Observation") -> str:
    """Which codes does THIS server use for a clinical term? Distinct (code, display) pairs with counts."""
    if resource_type not in _CODEABLE:
        return _error(f"resource_type must be one of {sorted(_CODEABLE)}")
    if not term.strip():
        return _error("term must not be empty")
    bundle = fhir.search(resource_type, **{"code:text": term.strip(), "_count": 100})
    found: dict[tuple, int] = {}
    for r in fhir.entries(bundle):
        for coding in (r.get(_CODEABLE[resource_type], {}).get("coding") or [])[:1]:
            key = (coding.get("code"), coding.get("display"))
            found[key] = found.get(key, 0) + 1
    codes = [{"code": c, "display": d, "seen_in_sample": n} for (c, d), n in sorted(found.items(), key=lambda x: -x[1])]
    return json.dumps({"term": term, "resource_type": resource_type, "codes": codes[:10],
                       "note": "text matching works on the start of the display text; "
                               "use a returned code with the 'code' search parameter"}, ensure_ascii=False)


REGISTRY_V2 = {"search_spec": search_spec, "fhir_search": fhir_search_v2,
               "fhir_read": fhir_read, "lookup_code": lookup_code}

SCHEMAS_V2 = SCHEMAS + [
    {"type": "function", "function": {
        "name": "fhir_read",
        "description": "Read ONE resource by its id. Read-only. Use it when you already know the id.",
        "parameters": {"type": "object", "properties": {
            "resource_type": {"type": "string", "enum": ALLOWED_RESOURCES},
            "id": {"type": "string", "description": "the resource id"},
        }, "required": ["resource_type", "id"]},
    }},
    {"type": "function", "function": {
        "name": "lookup_code",
        "description": ("Find which codes this server uses for a clinical term (a measurement, diagnosis, "
                        "medication or procedure). Returns code and display name pairs."),
        "parameters": {"type": "object", "properties": {
            "term": {"type": "string", "description": "the clinical term to look up"},
            "resource_type": {"type": "string", "enum": sorted(_CODEABLE), "description": "default Observation"},
        }, "required": ["term"]},
    }},
]

# "v1-data": the v1 tools minus search_spec. For environments without the spec index (Astro phase 2).
REGISTRY_DATA = {"fhir_search": fhir_search}
SCHEMAS_DATA = [sc for sc in SCHEMAS if sc["function"]["name"] == "fhir_search"]

def search_policy(query: str, k: int = 3) -> str:
    """Retrieve the policy passages closest in meaning to `query` (RAG over the synthetic policy documents)."""
    from core import policies

    hits = policies.search(query, k)
    return json.dumps([{"source": h["source"], "text": h["text"]} for h in hits])


REGISTRY_POLICY = {"search_policy": search_policy}
SCHEMAS_POLICY = [{
    "type": "function",
    "function": {
        "name": "search_policy",
        "description": "Search the organisation's access and privacy policies. Returns the closest passages, each "
                       "with the document and section it comes from.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "short search phrase, e.g. 'billing medication list'"},
        }, "required": ["query"]},
    },
}]

TOOLSETS = {
    "v1": (REGISTRY, SCHEMAS),
    "v2": (REGISTRY_V2, SCHEMAS_V2),
    "v1-data": (REGISTRY_DATA, SCHEMAS_DATA),
    "policy": (REGISTRY_POLICY, SCHEMAS_POLICY),
    # One agent with every tool: the single-agent baseline for the bus (step 15).
    "all": ({**REGISTRY, **REGISTRY_POLICY}, SCHEMAS + SCHEMAS_POLICY),
}
