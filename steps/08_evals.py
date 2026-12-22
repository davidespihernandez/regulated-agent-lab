"""Step 8: evals and model comparison.

Usage (repo root):
    uv run python steps/08_evals.py                          # qwen3:8b only, 3 repeats
    uv run python steps/08_evals.py --models qwen3:8b,gpt-oss:20b --repeats 3
    uv run python steps/08_evals.py --models deepseek-r1:14b --think

Models that are not installed are skipped (pull them first with `ollama pull <name>`).
Results are saved as JSON under data/results/ (git-ignored).
"""

import argparse
import importlib.util
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import evals, llm  # noqa: E402

def load_cases_module(name: str):
    """name = 'cases' (the step 8 battery) or 'cases_agents' (user-level cases, step 16)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / "industries" / "healthcare-fhir" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def installed_models() -> set[str]:
    with urllib.request.urlopen(llm.OLLAMA_URL + "/api/tags", timeout=10) as r:
        return {m["name"] for m in json.load(r)["models"]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default=llm.DEFAULT_MODEL)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--tools", default="v1", help="tool sets to compare, e.g. v1,v2 (v2 = fhir_read + lookup_code + clearer errors)")
    ap.add_argument("--think", action="store_true", help="enable the model's reasoning phase")
    ap.add_argument("--mcp", action="store_true", help="get the tools from an MCP server (core/mcp_server.py) instead of in-process")
    ap.add_argument("--enforce-roles", action="store_true", help="pass each case's role to the tool layer (core/disclosure.py)")
    ap.add_argument("--cases", default="cases", help="cases module: cases (default) or cases_agents")
    args = ap.parse_args()
    cases_mod = load_cases_module(args.cases)

    have = installed_models()
    wanted = [m.strip() for m in args.models.split(",")]
    models = [m for m in wanted if m in have or f"{m}:latest" in have]
    for m in set(wanted) - set(models):
        print(f"skipping {m}: not installed (ollama pull {m})")
    if not models:
        sys.exit("no models to run")

    print("== Retrieval (no LLM involved) ==")
    for query, needle in getattr(cases_mod, "RETRIEVAL", []):
        hit = evals.retrieval_hit(query, needle)
        print(f"  {'HIT ' if hit else 'MISS'}  {query!r} -> a chunk containing {needle!r}")

    cases = cases_mod.build_cases()
    print("\n== Are the cases solvable? (reference solutions through the real tool) ==")
    if not evals.verify_cases(cases):
        sys.exit("some reference solutions fail: fix the cases before blaming any model")
    print(f"\n== Agent: {len(cases)} cases x {args.repeats} repeats x {len(models)} model(s) x {len(args.tools.split(','))} toolset(s) ==")
    runs = evals.run_all(cases, models, args.repeats, think={m: args.think for m in models},
                         toolsets=[t.strip() for t in args.tools.split(",")], mcp=args.mcp,
                         enforce_roles=args.enforce_roles)

    print("\n" + evals.summarize(runs))
    out = ROOT / "data" / "results"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"evals-{time.strftime('%Y%m%d-%H%M%S')}.json"
    evals.save(runs, str(path))
    print(f"\nsaved {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
