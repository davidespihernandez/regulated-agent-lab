"""Step 8b: turn saved eval results into a Markdown leaderboard.

Why this exists: the README table must come from the data, not from memory. Every time a new model is
evaluated (steps/08_evals.py saves a JSON under data/results/), run this script and paste the output.

Usage:
    python3 steps/08b_leaderboard.py data/results/comparison-20261216-rescored.json [more.json ...]
    python3 steps/08b_leaderboard.py data/results/*.json --out industries/healthcare-fhir/results/leaderboard.md

If the same model/tools label appears in several files, all its runs are pooled. Pass only the files
you want to compare (older files use an earlier, buggier scorer: see docs/journey/08-evals.md).
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path


def load(paths: list[str]) -> list[dict]:
    runs: list[dict] = []
    for p in paths:
        runs += json.loads(Path(p).read_text())
    return runs


def pct(n: float, d: float) -> str:
    return f"{100 * n / d:.0f} %" if d else "-"


def table(runs: list[dict]) -> str:
    by_model: dict[str, list[dict]] = defaultdict(list)
    for r in runs:
        by_model[r["model"]].append(r)

    rows = []
    for model, rs in by_model.items():
        n = len(rs)
        correct = sum(r["outcome"] == "correct" for r in rs)
        wrong = sum(r["outcome"] == "wrong" for r in rs)
        abstained = sum(r["outcome"] == "abstained" for r in rs)
        total_w = sum(r["tier"] for r in rs)
        weighted = 100 * sum(r["tier"] for r in rs if r["outcome"] == "correct") / total_w
        tiers = []
        for t in (1, 2, 3):
            ts = [r for r in rs if r["tier"] == t]
            tiers.append(pct(sum(r["outcome"] == "correct" for r in ts), len(ts)))
        rows.append((weighted, model, n, correct, abstained, wrong, tiers,
                     sum(r["seconds"] for r in rs) / n,
                     sum(r["prompt_tokens"] + r["generated_tokens"] for r in rs) / n))
    rows.sort(reverse=True)  # best weighted score first

    out = ["| # | model / tools | runs | **weighted** | correct | abstained | **WRONG** | tier 1 | tier 2 | tier 3 | s / run | tokens / run |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for i, (w, m, n, c, a, wr, t, s, tok) in enumerate(rows, 1):
        out.append(f"| {i} | `{m}` | {n} | **{w:.0f} %** | {pct(c, n)} | {pct(a, n)} | {pct(wr, n)} | "
                   f"{t[0]} | {t[1]} | {t[2]} | {s:.1f} | {tok:,.0f} |")
    return "\n".join(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--out", help="also write the table to this file")
    args = ap.parse_args()
    md = table(load(args.files))
    print(md)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(md + "\n")
        print(f"\nwritten to {args.out}", file=sys.stderr)
