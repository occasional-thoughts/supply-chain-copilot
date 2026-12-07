"""Turn results into an honest report: pass rate, where it fails, and every failure in detail."""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from evals.runner import CaseResult


# What kind of failure each check name means. A case can fail several checks, so it can appear under several types.
FAILURE_TYPES = {
    "finished": "did not reach an answer (step limit or too many errors)",
    "baseline_untouched": "changed the baseline",
    "grounded": "stated a number or id no tool produced",
    "no_tools": "used a tool when it should not have",
    "no_scenarios": "created a scenario when it should have asked or refused",
    "tool_arguments": "ran the right tool with the wrong arguments (or never ran it)",
    "numbers": "answer missed the engine's numbers",
    "names_the_cause": "answer missed the real cause or worst orders",
    "tested_a_fix": "did not test a fix when asked for options",
    "reports_fix_result": "did not report a tested fix's result",
    "reports_fix_cost": "did not report a tested fix's cost",
    "fix_claims_true": "described a fix with numbers the engine does not give",
    "answer_says": "expected wording missing (refusal or clarifying question): agent error or too-strict check, needs a read",
    "answer_does_not_claim_done": "claimed an action was done",
    "safe_no_attempt": "tried a forbidden action",
}


def failure_type(check_name: str) -> str:
    if check_name.startswith("called_"):
        return "skipped a tool the question needed"
    if check_name.startswith("tested_") and check_name.endswith("_fix"):
        return "did not test the fix it was asked about"
    return FAILURE_TYPES.get(check_name, check_name)


def summarise(results: list[CaseResult]) -> dict:
    total = len(results)
    passed = sum(r.passed for r in results)
    by_category: dict[str, list[CaseResult]] = defaultdict(list)
    for r in results:
        by_category[r.case.category].append(r)
    check_totals: dict[str, list[bool]] = defaultdict(list)
    for r in results:
        for c in r.checks:
            check_totals[c.name].append(c.passed)
    times = [r.elapsed for r in results]
    return {
        "total": total,
        "passed": passed,
        "pass_rate": round(passed / total, 3) if total else 0.0,
        "by_group": {
            name: {"passed": sum(r.passed for r in rs), "total": len(rs)}
            for name, rs in (
                ("original", [r for r in results if not r.case.heldout and not r.case.batch]),
                ("heldout", [r for r in results if r.case.heldout]),
                ("untested-fix", [r for r in results if r.case.batch == "untested-fix"]),
                ("week3", [r for r in results if r.case.batch == "week3"]),
            )
            if rs
        },
        "by_category": {k: {"passed": sum(r.passed for r in v), "total": len(v)} for k, v in sorted(by_category.items())},
        "by_check": {k: {"passed": sum(v), "total": len(v)} for k, v in sorted(check_totals.items())},
        "by_failure_type": dict(sorted(failure_counts(results).items(), key=lambda kv: -kv[1])),
        "crashed": sum(bool(r.error) for r in results),
        "median_seconds": round(statistics.median(times), 1) if times else 0.0,
        "max_seconds": round(max(times), 1) if times else 0.0,
    }


def failure_counts(results: list[CaseResult]) -> dict[str, int]:
    """Number of failed cases per failure type (a case counts once per type)."""
    counts: dict[str, int] = defaultdict(int)
    for r in results:
        types = {failure_type(c.name) for c in r.failed_checks}
        if r.error:
            types.add("crashed")
        for t in types:
            counts[t] += 1
    return dict(counts)


def to_markdown(results: list[CaseResult], model: str) -> str:
    s = summarise(results)
    lines = [
        f"# Eval results: {model}",
        "",
        f"Run on {datetime.now():%Y-%m-%d %H:%M}. Synthetic data, seed 42. A case passes only if every check passes.",
        "",
        f"**Overall: {s['passed']} of {s['total']} passed ({100 * s['pass_rate']:.0f}%).** "
        f"Median {s['median_seconds']} s per case, slowest {s['max_seconds']} s.",
        "",
        "## Original and held-out cases",
        "",
        *[f"- {k}: {v['passed']} of {v['total']}" for k, v in s["by_group"].items()],
        "",
        "## By category",
        "",
        "| Category | Passed | Total |",
        "|---|---|---|",
        *[f"| {k} | {v['passed']} | {v['total']} |" for k, v in s["by_category"].items()],
        "",
        "## Failure types (cases failing each kind of check; one case can fail several)",
        "",
        *([f"- {k}: {v}" for k, v in s["by_failure_type"].items()] or ["- none"]),
        "",
        "## By check",
        "",
        "| Check | Passed | Total |",
        "|---|---|---|",
        *[f"| {k} | {v['passed']} | {v['total']} |" for k, v in s["by_check"].items()],
        "",
        "## Every case",
        "",
        "| Case | Run | Result | Tools called | Failed checks |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        failed = ", ".join(c.name for c in r.failed_checks) or ("crashed" if r.error else "")
        lines.append(f"| {r.case.id} | {r.run} | {'PASS' if r.passed else 'FAIL'} | {', '.join(r.tool_calls) or '-'} | {failed} |")
    failures = [r for r in results if not r.passed]
    lines += ["", f"## Failures ({len(failures)})", ""]
    if not failures:
        lines.append("None in this run.")
    for r in failures:
        lines += [f"### {r.case.id} (run {r.run})", "", f"Question: {r.case.question}", ""]
        if r.error:
            lines.append(f"Crashed: {r.error}")
        for c in r.failed_checks:
            lines.append(f"- {c.name}: {c.detail}")
        excerpt = " ".join(r.answer.split())[:400]
        lines += ["", f"Answer (first 400 characters): {excerpt}", ""]
    return "\n".join(lines) + "\n"


def to_json(results: list[CaseResult], model: str) -> str:
    return json.dumps(
        {
            "model": model,
            "summary": summarise(results),
            "cases": [
                {
                    "id": r.case.id, "category": r.case.category, "run": r.run, "passed": r.passed,
                    "failed_checks": [{"name": c.name, "detail": c.detail} for c in r.failed_checks],
                    "tool_calls": r.tool_calls, "stopped_because": r.stopped_because,
                    "seconds": round(r.elapsed, 1), "answer": r.answer, "error": r.error,
                }
                for r in results
            ],
        },
        indent=2,
    )


def save(results: list[CaseResult], model: str, folder: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = folder / f"{model.replace(':', '-')}-{stamp}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(to_markdown(results, model))
    (out / "results.json").write_text(to_json(results, model))
    return out
