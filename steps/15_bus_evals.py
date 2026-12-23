"""Step 15: the same 22 eval cases, but through the Kafka coordinator instead of the direct agent loop.

Question this answers: does putting a bus (coordinator + specialists) between the user and the tools cost
accuracy, or only time?

Prerequisites: Redpanda running (docs/journey/14-kafka-agents.md), HAPI loaded with the 31 patients, Ollama running.

Usage (repo root):
    uv run python steps/15_bus_evals.py --repeats 3
    uv run python steps/15_bus_evals.py --repeats 3 --compare data/results/evals-<timestamp>.json

The script starts the two specialists itself (as child processes) and stops them when it finishes.

How a bus run is scored (so the comparison with the direct loop is fair):
  * The final answer is LLM-written, so it carries no machine-readable status. We use an objective signal
    instead: if NO specialist returned status "answered" (all abstained, were skipped or timed out), the run
    counts as "abstained". Otherwise the final text is checked with the same checker as the direct loop.
  * Token counts are not collected through the bus, so the token column shows 0 for bus rows.
"""

import argparse
import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import evals, llm  # noqa: E402
from core.bus import coordinator, kafka  # noqa: E402

def load_cases_module(name: str):
    """name = 'cases' (the step 8 battery) or 'cases_agents' (user-level cases, step 16)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / "industries" / "healthcare-fhir" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

SPECIALISTS = ("data", "policy")


def start_specialists(models: dict[str, str], log_path: Path) -> list[subprocess.Popen]:
    """Start one process per specialist, each with its own model (`models["data"]`, `models["policy"]`).
    They read tasks from Kafka from the beginning, so it does not matter that the first question may be
    sent before they have finished loading."""
    log = open(log_path, "w")  # noqa: SIM115 - kept open for the children's lifetime
    return [
        subprocess.Popen([sys.executable, "-u", str(ROOT / "steps" / "14_kafka_agents.py"), "specialist", name],
                         stdout=log, stderr=subprocess.STDOUT, env={**os.environ, "LAB_MODEL": models[name]}, cwd=ROOT)
        for name in SPECIALISTS
    ]


def label_of(models: dict[str, str]) -> str:
    """`gpt-oss:20b/bus` when one model does everything, else which model does which job."""
    if len(set(models.values())) == 1:
        return f"{models['coordinator']}/bus"
    return "bus[" + ",".join(f"{k[:3]}={v}" for k, v in models.items()) + "]"


def stop(procs: list[subprocess.Popen]) -> None:
    for p in procs:
        p.terminate()
    for p in procs:
        try:
            p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            p.kill()


async def run_case_via_bus(case: evals.Case, models: dict[str, str], repeat: int, enforce_roles: bool = False) -> evals.Run:
    t0 = time.time()
    label = label_of(models) + ("+roles" if enforce_roles else "")
    try:
        out = await coordinator.ask(case.question, session_id=f"eval-{case.id}-{repeat}-{int(t0)}",
                                    model=models["coordinator"], emit=lambda *_: None,
                                    role=case.role if enforce_roles else None)
    except Exception as e:  # noqa: BLE001 - one broken run must not stop the comparison
        return evals.Run(label, case.id, case.kind, case.tier, "error", "error", "", [], None, 0,
                         round(time.time() - t0, 1), 0, 0, str(e)[:200])
    return _run_from_output(case, label, out, t0)


def _run_from_output(case: evals.Case, label: str, out: dict, t0: float) -> evals.Run:
    results = out["results"]
    # With patient-data tasks, the run answered only if a data task did. The policy step (always present since
    # step 17) answers almost everything ("depends on the role") and must not turn a data abstention into an answer.
    data = [r for r in results if r["specialist"] == "data"]
    answered = any(r["status"] == "answered" for r in (data or results))
    fake = SimpleNamespace(status="answered" if answered else "abstained", answer=out["answer"])
    tools = [c.split("(")[0] for r in results for c in r.get("tool_calls", [])]
    return evals.Run(
        label, case.id, case.kind, case.tier, evals.score(case, fake), fake.status, out["answer"][:2000], tools,
        (case.expect_tool in tools) if case.expect_tool else None,
        sum(r.get("model_calls", 0) for r in results), round(time.time() - t0, 1), 0, 0,
    )


def _ast_chat(prompt: str, project_dir: Path, timeout: float = 900) -> str:
    """One message to the agent of an Astro project that is already running locally. stdout is only the final reply."""
    p = subprocess.run(["ast", "chat", prompt, "--non-interactive"], cwd=project_dir, capture_output=True, text=True,
                       timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:200] or f"ast chat exit {p.returncode}")
    return p.stdout


async def run_case_via_astro(case: evals.Case, project_dir: Path, enforce_roles: bool) -> evals.Run:
    """Same case, same scoring, but the question goes through `ast chat` to the coordinator running in Astro (step 24).
    The role travels as "as <role>:", which the blueprint honours only while DEMO_ROLE_PREFIX=1."""
    t0 = time.time()
    label = "astro/bus" + ("+roles" if enforce_roles else "")
    role = case.role if enforce_roles else None
    try:
        raw = await asyncio.to_thread(_ast_chat, f"eval: as {role or 'none'}: {case.question}", project_dir)
        out = json.loads(raw)
    except Exception as e:  # noqa: BLE001 - one broken run must not stop the comparison
        return evals.Run(label, case.id, case.kind, case.tier, "error", "error", "", [], None, 0,
                         round(time.time() - t0, 1), 0, 0, str(e)[:200])
    return _run_from_output(case, label, out, t0)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=llm.DEFAULT_MODEL, help="the model for every job unless overridden below")
    ap.add_argument("--coordinator-model", help="model for the planner and the final merge (default: --model)")
    ap.add_argument("--policy-model", help="model for the policy specialist (default: --model)")
    ap.add_argument("--data-model", help="model for the data specialist (default: --model)")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--cases", default="cases", help="cases module: cases (default) or cases_agents")
    ap.add_argument("--enforce-roles", action="store_true", help="pass each case's role to the tool layer (core/disclosure.py)")
    ap.add_argument("--via-astro", type=Path, help="send the questions to the coordinator of this running Astro project "
                    "(a directory with astropods.yml) instead of starting specialists on this machine")
    ap.add_argument("--compare", help="a results JSON from steps/08_evals.py to print side by side")
    args = ap.parse_args()

    cases = load_cases_module(args.cases).build_cases()
    print("== Are the cases solvable? (reference solutions through the real tool) ==")
    if not evals.verify_cases(cases):
        sys.exit("some reference solutions fail: fix the cases before blaming the agent")

    if not args.via_astro:
        await kafka.ensure_topics()
    out_dir = ROOT / "data" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    models = {"coordinator": args.coordinator_model or args.model, "policy": args.policy_model or args.model,
              "data": args.data_model or args.model}
    procs = [] if args.via_astro else start_specialists(models, out_dir / f"bus-specialists-{stamp}.log")
    runs: list[evals.Run] = []
    try:
        where = f"Astro project {args.via_astro.name}" if args.via_astro else f"the bus on this machine {models}"
        print(f"\n### {len(cases)} cases x {args.repeats} repeats through {where}")
        for case in cases:
            for i in range(args.repeats):
                r = (await run_case_via_astro(case, args.via_astro, args.enforce_roles) if args.via_astro
                     else await run_case_via_bus(case, models, i, args.enforce_roles))
                runs.append(r)
                print(f"  {case.id:<22} run {i + 1}/{args.repeats}  {r.outcome:<9} {r.seconds:>5.1f}s  {r.error}", flush=True)
    finally:
        stop(procs)

    path = out_dir / f"bus-evals-{stamp}.json"
    evals.save(runs, str(path))
    all_runs = list(runs)
    if args.compare:
        all_runs += [evals.Run(**d) for d in json.loads(Path(args.compare).read_text())]
    print("\n" + evals.summarize(all_runs))
    print(f"\nsaved {path.relative_to(ROOT)}")


if __name__ == "__main__":
    asyncio.run(main())
