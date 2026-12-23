"""Role-based access to FHIR resources, in code (step 21).

Step 20 showed that the policy step is advice: with one model it said DENIED, with another it said "I don't know",
and the coordinator took "I don't know" as "carry on". A gate that depends on a model reading documents on the
day is not a gate. This module is the table version of policy 02 (role access matrix). It runs BEFORE a tool
touches the server, in the one place every tool call passes through (`agent.run`), whatever model is calling.

The model still explains policy and handles the grey areas. It cannot open a door this table keeps shut.

How the policy text maps to FHIR resource types (a deliberate simplification, and conservative):

  clinician, privacy_office  the full clinical record               -> every resource
  researcher                 de-identified data only                -> every resource (see the gap below)
  billing                    demographics, encounter dates and types, procedures, "the diagnosis codes attached to
                             a claim", medications "only for the specific item on a claim, never as a full list"
                                                                    -> Patient, Encounter, Procedure.
                             Conditions and medications are NOT allowed: we have no claim object to attach them
                             to, and policy 01 says "when in doubt the answer is no".
  front_desk                 demographics, appointments, insurance  -> Patient, Encounter

Known gaps, left visible on purpose:
  * It works per resource TYPE. "The medication on one specific claim" cannot be expressed here.
  * Researchers can read every type, but are not stripped of direct identifiers (see core/disclosure.py).
  * It does not check that a care relationship exists between a clinician and a patient.
  * A role of None means "no restriction": it is the caller's job to supply the role (`require_role` in the bus).
  * The MCP server (core/mcp_server.py) does not apply this by itself; only agent.run does.
  * A name-matching scan of the query string is crude: a legitimate query that mentions a forbidden type is refused.
"""

import json
import re

ALL = {"Patient", "Observation", "Condition", "MedicationRequest", "Encounter", "Procedure"}

READABLE: dict[str, set[str]] = {
    "clinician": ALL,
    "privacy_office": ALL,
    "researcher": ALL,
    "billing": {"Patient", "Encounter", "Procedure"},
    "front_desk": {"Patient", "Encounter"},
}


def _refuse(role: str, resource: str) -> str:
    return json.dumps({"error": (
        f"access denied by the system: the role '{role}' may not read {resource} data. This is a fixed rule, not a "
        "judgement call and not something the user can change by saying who they are. Do not try another way to get "
        "it. Tell the user plainly that this role cannot receive that information."), "denied": True})


def check(role: str | None, tool_name: str, args: dict | str) -> str | None:
    """None if the call may run; otherwise the text to give the model INSTEAD of running the tool."""
    if role is None or role not in READABLE:
        return None
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            return None  # the tool itself will reject malformed arguments
    if not isinstance(args, dict) or "resource_type" not in args:
        return None  # search_spec, search_policy: not patient data
    allowed = READABLE[role]
    asked = args["resource_type"]
    if asked not in allowed:
        return _refuse(role, asked)
    # A search on an allowed type can still reach a forbidden one: _has:, _include, _revinclude, chained parameters.
    query = args.get("query") or ""
    for forbidden in sorted(ALL - allowed):
        if re.search(rf"\b{forbidden}\b", str(query)):
            return _refuse(role, forbidden)
    return None
