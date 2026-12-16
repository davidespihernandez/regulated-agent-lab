"""Step 8c: re-score saved results after a checker fix, without re-running any model.

Why: when we find a bug in a checker (curly apostrophes, look-alike hyphens...), re-running every model
costs hours. The saved answers let us re-apply the fixed checkers instead.

Rules, because re-scoring can quietly cheat:
  * Only runs scored "wrong" are re-checked, and they can only be upgraded to "correct". A checker fix that
    adds matches can never make a correct answer wrong; and truncated stored text can only hide matches.
  * Original files are never modified; the output goes to a new "<name>-rescored2.json".
  * Every change is printed, so you can read the raw answer before trusting it.

Usage: python3 steps/08c_rescore.py data/results/a.json data/results/b.json ...
"""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import evals  # noqa: E402

spec = importlib.util.spec_from_file_location("cases", Path(__file__).resolve().parent.parent / "industries/healthcare-fhir/cases.py")
cases_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cases_mod)
CASES = {c.id: c for c in cases_mod.build_cases()}


def main(paths: list[str]) -> None:
    for path in paths:
        runs = json.loads(Path(path).read_text())
        changed = []
        for r in runs:
            if r["outcome"] != "wrong" or r["status"] != "answered":
                continue
            case = CASES.get(r["case_id"])
            if case is None:
                continue
            new = evals.score(case, SimpleNamespace(status=r["status"], answer=r["answer"]))
            if new == "correct":
                r["outcome"] = "correct"
                changed.append(r)
        out = Path(path).with_name(Path(path).stem.replace("-rescored2", "") + "-rescored2.json")
        out.write_text(json.dumps(runs))
        print(f"{Path(path).name}: {len(changed)} upgraded -> {out.name}")
        for r in changed:
            print(f"    {r['model']:<22} {r['case_id']:<24} {r['answer'][:90]!r}")


if __name__ == "__main__":
    main(sys.argv[1:])
