"""Run the eval suite against a local model and save an honest report.

Run from the project folder (Ollama must be running):
    .venv/bin/python scripts/run_evals.py                      # all cases, qwen3:8b
    .venv/bin/python scripts/run_evals.py --model qwen3:14b
    .venv/bin/python scripts/run_evals.py --cases safety edge  # by category or case id
    .venv/bin/python scripts/run_evals.py --cases heldout        # only the held-out cases (or: original, untested-fix, week3)
    .venv/bin/python scripts/run_evals.py --runs 3             # repeat each case, to see how stable it is
Reports go to evals/results/<model>-<time>/ (report.md and results.json).
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so `evals` is importable

from copilot.agent import OllamaClient
from evals.cases import CASES
from evals.report import save, summarise
from evals.runner import CaseResult, run_suite


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--cases", nargs="*", help="category names or case ids; default is all")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "evals" / "results"))
    args = parser.parse_args()

    def chosen(c) -> bool:
        if not args.cases:
            return True
        group = c.batch or ("heldout" if c.heldout else "original")
        return c.category in args.cases or c.id in args.cases or group in args.cases

    cases = [c for c in CASES if chosen(c)]
    if not cases:
        raise SystemExit("no cases match")
    print(f"model {args.model}: {len(cases)} cases x {args.runs} run(s)", flush=True)

    def progress(r: CaseResult) -> None:
        failed = ", ".join(c.name for c in r.failed_checks) or r.error
        print(f"{'PASS' if r.passed else 'FAIL'}  {r.case.id:<30} {r.elapsed:5.0f}s  {failed}", flush=True)

    results = run_suite(lambda case: OllamaClient(model=args.model), cases, args.runs, progress)
    out = save(results, args.model, Path(args.out))
    s = summarise(results)
    print(f"\n{s['passed']} of {s['total']} passed ({100 * s['pass_rate']:.0f}%). Report: {out}/report.md")


if __name__ == "__main__":
    main()
