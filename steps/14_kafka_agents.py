"""Step 14: agents that talk through Kafka (Redpanda).

Run each specialist in its own terminal, then ask a question:

    LAB_MODEL=gpt-oss:20b uv run python steps/14_kafka_agents.py specialist data
    LAB_MODEL=gpt-oss:20b uv run python steps/14_kafka_agents.py specialist data
    LAB_MODEL=gpt-oss:20b uv run python steps/14_kafka_agents.py ask "Can billing see the medication list of ...?"
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import llm, roles  # noqa: E402
from core.bus import coordinator, kafka, tracer  # noqa: E402
from core.bus.specialist import run_specialist  # noqa: E402


async def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("specialist")
    sp.add_argument("name", choices=["data", "policy"])
    q = sub.add_parser("ask")
    q.add_argument("question")
    q.add_argument("--session", default="demo")
    q.add_argument("--require-role", action="store_true", help="if no --role is given, ask for one and run nothing")
    q.add_argument("--role", default=None, choices=roles.ROLES, help="the caller's role for the tool layer, e.g. researcher (the program sets it; the user's words do not)")
    args = ap.parse_args()
    await kafka.ensure_topics()

    if args.cmd == "specialist":
        await run_specialist(args.name, llm.DEFAULT_MODEL)
        return

    t0 = time.time()
    stop = asyncio.Event()
    watcher = asyncio.create_task(tracer.trace(stop, t0))
    await asyncio.sleep(1.5)  # let the tracer join its group and fix its position first
    out = await coordinator.ask(
        args.question, args.session, llm.DEFAULT_MODEL, emit=lambda s: print(f"+{time.time() - t0:6.1f}s  coordinator: {s}", flush=True),
        role=args.role, require_role=args.require_role,
    )
    await asyncio.sleep(1)
    stop.set()
    await watcher
    print(f"\n=== FINAL ANSWER ({time.time() - t0:.1f}s) ===\n{out['answer']}")


if __name__ == "__main__":
    asyncio.run(main())
