"""The data quality report: generated from the checks, the cleaning rules and the profile, never written by hand."""

from __future__ import annotations

from copilot.realdata.clean import CleaningResult


def _n(x: int | float) -> str:
    return f"{x:,}"


def render_report(result: CleaningResult, source: str = "M5 Forecasting Accuracy (sales_train_evaluation)") -> str:
    p = result.profile
    lines = [
        "# Data quality report",
        "",
        f"Source: {source}. Generated automatically by `scripts/m5_clean.py`; do not edit by hand.",
        f"Period: {p['first_date']} to {p['last_date']} ({_n(p['days'])} days). {_n(p['series'])} series, {_n(p['rows'])} series-days.",
        "",
        "## 1. Is the data well formed?",
        "",
        "| Check | Result | Detail |",
        "|---|---|---|",
        *[f"| {c.name} | {'pass' if c.passed else 'FAIL'} | {c.detail} |" for c in result.checks],
        "",
        "An error-level failure stops the cleaning run. All checks above " + ("passed." if all(c.passed for c in result.checks) else "did NOT pass."),
        "",
        "## 2. What the cleaning step changed or flagged",
        "",
        "| Rule | Action | Rows | Series | Units in those rows | Why |",
        "|---|---|---|---|---|---|",
        *[f"| {r.rule} | {r.action} | {_n(r.rows)} | {_n(r.series)} | {_n(r.units)} | {r.reason} |" for r in result.rules],
        "",
        f"Closed days found: {', '.join(p['closed_days']) or 'none'}.",
        "Nothing is deleted. The original sales are kept in `sales_raw`; the cleaned column is `sales`, with missing values where the rule says the day is not demand.",
        "",
        "## 3. What the data looks like after cleaning",
        "",
        f"- Units: {_n(p['units_raw'])} raw, {_n(p['units_clean'])} after cleaning.",
        f"- Zero-sales share: {p['zero_share_raw_pct']}% raw, {p['zero_share_clean_pct']}% of the days that count as demand.",
        f"- {p['missing_after_cleaning_pct']}% of series-days are now missing (not on sale or store closed).",
        f"- {p['series_launching_after_first_day_pct']}% of series start selling after the first day of the data.",
        f"- Series that never sell: {_n(p['series_never_selling'])}.",
        "",
        "Demand shape, on days that count as demand (Syntetos-Boylan classes):",
        "",
        "| Class | Series | Share |",
        "|---|---|---|",
        *[f"| {c['class']} | {_n(c['series'])} | {c['share_pct']}% |" for c in p["demand_classes"]],
        "",
        "Most series are intermittent or lumpy, so any accuracy measure over all series is dominated by the few high-volume ones.",
        "",
        "By category:",
        "",
        "| Category | Series | Units | Share |",
        "|---|---|---|---|",
        *[f"| {c['category']} | {_n(c['series'])} | {_n(c['units'])} | {c['share_pct']}% |" for c in p["by_category"]],
        "",
        "## 4. What this report cannot tell you",
        "",
        "- Whether a flagged price or spike is an error or real. They are flagged, not changed.",
        "- Whether the store closure and launch rules are right for any other dataset: they were derived from M5.",
        "- Anything about real supplier lead times or bills of materials: those stay synthetic (see DATA.md).",
        "",
    ]
    return "\n".join(lines)
