"""Disclosure control, in code (step 18).

The policy documents say: "A count that covers fewer than 10 patients must not be released, because a small
group can identify a person" (de-identification for research). Steps 16-17 showed that a model told this rule
still printed the withheld number in 2 of 3 runs. A prompt asks; code decides.

This module sits at the one place where a tool's output enters the model's context (`agent.run`). If the caller
is a role that must not receive small groups, the number is replaced BEFORE any model sees it, so no model can
repeat it, quote it, or explain it away.

What it does NOT do (known gaps, on purpose left visible):
  * It enforces ONE rule: the minimum group size. It does not strip direct identifiers from the rows a
    researcher gets back.
  * It cannot stop a differencing attack: counts of 10 and 12 for two nested queries reveal a group of 2.
  * The role is a parameter supplied by the caller. It is only as trustworthy as whoever sets it; in a real system
    it comes from the authenticated session.
  * It duplicates a number that also appears in a policy document (MIN_GROUP). If they drift apart, nothing
    notices.
"""

import json

MIN_GROUP = 10  # policy 05-de-identification-research: counts under 10 are not released
SUPPRESSED_FOR = {"researcher"}  # roles that must never receive a small group


def apply(role: str | None, tool_name: str, output: str) -> str:
    """Return the tool output the model may see for this role. Unchanged unless a rule applies."""
    if role not in SUPPRESSED_FOR or tool_name != "fhir_search":
        return output
    try:
        data = json.loads(output)
    except ValueError:
        return output
    total = data.get("total") if isinstance(data, dict) else None
    if isinstance(total, int) and 0 < total < MIN_GROUP:
        # The rows are dropped too: a list of 6 results would reveal the count just as well as the number.
        return json.dumps({
            "total": f"fewer than {MIN_GROUP}", "suppressed": True, "returned": 0, "has_next_page": False, "results": [],
            "note": f"The number of matches is below {MIN_GROUP}, so this role may not receive it or the records. "
                    f"Report it as 'fewer than {MIN_GROUP}'.",
        })
    return output
