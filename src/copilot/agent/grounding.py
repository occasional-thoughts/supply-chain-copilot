"""Grounding check: does every number and id in the answer come from a tool result?

A small model can sound confident and still make a number up, or name a
material or scenario that does not exist. This check finds numbers and ids in
the final answer that no tool produced, so the answer can be rejected,
corrected or flagged. It checks numbers and ids only. It cannot tell whether
the wording around a correct number is right, or whether a recommendation is wise.

Deliberate leniency (documented, not hidden):
* whole numbers from 0 to 10 are ignored ("three options", "2 fixes")
* dates and ids (SC-001, RM-102) are not treated as numbers
* a ratio such as 0.944 also allows "94.4" and "94"; a negative delta also allows its absolute value
* a DIFFERENCE is allowed when both numbers are values of the same field (orders_late 115 and 40 allow 75; on_time
  percentages 98.1 and 97.9 allow 0.2). This is correct arithmetic on tool numbers, not an invention. It is narrow
  on purpose: a difference between two unrelated fields is still flagged. It can still accept an invented number
  that happens to equal such a difference.
* a period in the planner's question is converted to days: "three weeks" allows 21, "a fortnight" 14, "a month" 30
  (a rough month), "a year" 365
"""

from __future__ import annotations

import json
import re
from typing import Any

_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_ID = re.compile(r"\b[A-Za-z]{1,5}-\d+\b")
# Ids this system uses: scenarios, products, materials, orders, suppliers, purchase orders, webhooks.
_KNOWN_ID = re.compile(r"\b(?:SC|FG|SA|RM|SO|SUP|PO|RCPT|WH)-\d+\b")
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> list[str]:
    """Numbers as written, with dates and ids removed."""
    cleaned = _ID.sub(" ", _DATE.sub(" ", text))
    return [m.group(0) for m in _NUMBER.finditer(cleaned)]


def _walk(value: Any, out: list[float]) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        out.append(float(value))
    elif isinstance(value, dict):
        for v in value.values():
            _walk(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _walk(v, out)
    elif isinstance(value, str):
        # Numbers inside text fields (a scenario name, a rationale) count as supplied.
        out.extend(float(n.replace(",", "")) for n in numbers_in(value))


def supplied_numbers(results: list[Any], extra_text: str = "") -> list[float]:
    """Every number the model was legitimately given: tool results and the user's question."""
    out: list[float] = []
    for result in results:
        _walk(result, out)
    out.extend(float(n.replace(",", "")) for n in numbers_in(extra_text))
    return out


_COUNT_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
_PERIOD = re.compile(r"\b(\d+|" + "|".join(_COUNT_WORDS) + r")[\s-]+(week|fortnight|month|year)s?\b", re.I)
_PERIOD_DAYS = {"week": 7, "fortnight": 14, "month": 30, "year": 365}


def question_numbers(text: str) -> list[float]:
    """Day counts implied by periods in the question: "three weeks" -> 21."""
    out = []
    for m in _PERIOD.finditer(text):
        count = int(m.group(1)) if m.group(1).isdigit() else _COUNT_WORDS[m.group(1).lower()]
        out.append(float(count * _PERIOD_DAYS[m.group(2).lower()]))
    return out


def _leaf_values(value: Any, key: str, out: dict[str, list[float]]) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        out.setdefault(key, []).append(float(value))
    elif isinstance(value, dict):
        for k, v in value.items():
            _leaf_values(v, k, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _leaf_values(v, key, out)


def derived_differences(results: list[Any]) -> list[float]:
    """Differences between two values of the same field, across all tool results."""
    by_field: dict[str, list[float]] = {}
    for result in results:
        _leaf_values(result, "", by_field)
    out: list[float] = []
    for values in by_field.values():
        distinct = sorted(set(values))
        if len(distinct) > 40:
            continue  # a long list (e.g. every order's late days) would accept almost any number
        out.extend(round(abs(a - b), 6) for i, a in enumerate(distinct) for b in distinct[i + 1:])
    return out


def _matches(written: str, supplied: list[float]) -> bool:
    value = float(written.replace(",", ""))
    decimals = len(written.split(".")[1]) if "." in written else 0
    for v in supplied:
        candidates = [v, abs(v)]
        if 0 <= abs(v) <= 1:
            candidates.append(100 * abs(v))  # a ratio shown as a percentage
        for c in candidates:
            if abs(round(c, decimals) - value) < 1e-9:
                return True
    return False


def ungrounded_numbers(answer: str, results: list[Any], question: str = "") -> list[str]:
    """Numbers in the answer that no tool result (or the question) supports."""
    supplied = supplied_numbers(results, question) + question_numbers(question) + derived_differences(results)
    bad = []
    for written in numbers_in(answer):
        value = float(written.replace(",", ""))
        if "." not in written and value <= 10:
            continue  # small whole numbers are ignored
        if not _matches(written, supplied):
            bad.append(written)
    return bad


def as_json(value: Any) -> str:
    return json.dumps(value, default=str, separators=(",", ":"))


def ungrounded_ids(answer: str, results: list[Any], question: str = "") -> list[str]:
    """Ids in the answer (SC-001, RM-102...) that no tool result or the question mentions."""
    haystack = " ".join([as_json(r) for r in results] + [question])
    seen: list[str] = []
    for token in _KNOWN_ID.findall(answer):
        if token not in seen and not re.search(rf"\b{re.escape(token)}\b", haystack):
            seen.append(token)
    return seen


def ungrounded_items(answer: str, results: list[Any], question: str = "") -> list[str]:
    """Numbers and ids in the answer that nothing supports."""
    return ungrounded_numbers(answer, results, question) + ungrounded_ids(answer, results, question)
