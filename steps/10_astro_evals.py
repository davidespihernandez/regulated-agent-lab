"""Step 10 (phase 2): the same questions, answered by the agent running inside Astro.

Two ways to run each case, with the SAME model, tools and checkers:
  local  core.agent.run() called in this process (what step 8 does)
  astro  `ast chat` sends the question to the agent running under `ast project start`

The only difference is the platform around the loop. If the scores match, porting to Astro cost no quality.
`ast chat` returns text only, so tool-level details (which tool, how many steps) are not available here;
they are in the container logs (`ast project logs`).

Needs: Ollama + the host FHIR server (as in step 8) and, for `astro`, `ast project start` running in
astro/david-espi-fhir-agent. With --toolset v1 the retriever differs by path: Chroma on the host for `local`,
pgvector inside the container for `astro` (phase 3). With v1-data the spec questions are skipped.
"""
import argparse
import importlib.util
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
PROJECT = ROOT / "astro" / "david-espi-fhir-agent"
sys.path.insert(0, str(ROOT))

from core import agent, evals  # noqa: E402

spec = importlib.util.spec_from_file_location("cases", ROOT / "industries" / "healthcare-fhir" / "cases.py")
cases_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cases_mod)


def run_via_astro(case: evals.Case, label: str) -> evals.Run:
    """Send one question to the local Astro agent with `ast chat` and score the text that comes back."""
    t0 = time.time()
    proc = subprocess.run(
        ["ast", "chat", case.question, "--non-interactive"],
        cwd=PROJECT, capture_output=True, text=True, timeout=600,
    )
    seconds = time.time() - t0
    answer = proc.stdout.strip()
    if proc.returncode != 0 or not answer:
        return evals.Run(label, case.id, case.kind, case.tier, "error", "error", answer, [], None, 0, seconds, 0, 0,
                         error=(proc.stderr or "no output").strip()[:300])
    # `ast chat` has no status field: the agent's abstention marker in the text is the only signal.
    status = "abstained" if agent.DONT_KNOW in evals.normalize(answer).upper() else "answered"
    outcome = evals.score(case, SimpleNamespace(status=status, answer=answer))
    return evals.Run(label, case.id, case.kind, case.tier, outcome, status, answer[:2000], [], None, 0, seconds, 0, 0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--via", default="local,astro", help="comma list: local, astro")
    ap.add_argument("--model", default="gpt-oss:20b")
    ap.add_argument("--toolset", default="v1-data", help="v1-data = fhir_search only; v1 = + search_spec (RAG)")
    ap.add_argument("--repeats", type=int, default=3)
    args = ap.parse_args()

    # The spec questions need search_spec. Only the data-only toolset lacks it, so only then are they skipped.
    with_spec = args.toolset != "v1-data"
    cases = [c for c in cases_mod.build_cases() if with_spec or c.kind != "spec"]
    print(f"== {len(cases)} cases" + ("" if with_spec else " (spec questions skipped: this toolset has no search_spec)") + " ==")
    print("== Are the cases solvable? ==")
    if not evals.verify_cases(cases):
        sys.exit("some reference solutions fail: fix the cases before blaming any platform")

    runs: list[evals.Run] = []
    for via in [v.strip() for v in args.via.split(",")]:
        label = f"{args.model}/{args.toolset}" + ("+astro" if via == "astro" else "")
        print(f"\n== {via}: {len(cases)} cases x {args.repeats} repeats -> {label} ==")
        for case in cases:
            for i in range(args.repeats):
                if via == "astro":
                    run = run_via_astro(case, label)
                else:
                    run = evals.run_case(case, args.model, toolset=args.toolset)
                runs.append(run)
                print(f"  {case.id:<28} #{i + 1} {run.outcome:<9} {run.seconds:5.1f}s", flush=True)

    print("\n" + evals.summarize(runs))
    out = ROOT / "data" / "results"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"astro-phase2-{time.strftime('%Y%m%d-%H%M%S')}.json"
    evals.save(runs, str(path))
    print(f"\nsaved {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
