"""Catch answers that describe what a fix does when no tool tested that fix.

`propose_fixes` only lists options. It carries no results. A small model sometimes writes the results anyway ("air freight
reduces late orders by 10, to 33") and the numbers are made up. The grounding check cannot always catch this: the number may
exist elsewhere in the tool results (35 is the air-freight result, but the model wrote it for the supplier switch), or be small enough to be ignored.

This check is about the fix, not about the number. A sentence that names a fix and states any number the planner was not given
about that fix (not in its description, not about the closure or the baseline) is a claim about its result. If that fix was never
tested, the loop tests it and makes the model answer from the real result.

Limits: it works from wording (air freight, alternate supplier), so a fix described in unusual words is missed; and it is
deliberately strict, so a harmless sentence can trigger a test. A needless test costs a scenario; a missed one costs a false claim.
"""

from __future__ import annotations

import re
from typing import Any, Sequence

from copilot.agent.grounding import _matches, numbers_in, supplied_numbers
from copilot.scenarios.changes import AirFreight, SwitchSupplier
from copilot.scenarios.fixes import Fix

_AIR = re.compile(r"air[- ]?freight|air[- ]?lift|by air\b|\bair\b", re.I)
_SUPPLIER = re.compile(
    r"(?:alternate|alternative|unaffected|another|different|new|other|backup) suppliers?|suppliers? (?:switch|swap|change)|"
    r"switch(?:ing)? (?:to )?(?:a |the )?suppliers?|buy(?:ing)? [^.]{0,60}supplier",
    re.I,
)


def _pattern_for(fix: Fix) -> re.Pattern[str] | None:
    first = fix.changes[0] if fix.changes else None
    if isinstance(first, AirFreight):
        return _AIR
    if isinstance(first, SwitchSupplier):
        return _SUPPLIER
    return None


def sentences(text: str) -> list[str]:
    """Split an answer into sentences and numbered list items."""
    parts = re.split(r"\n+|(?<=[.;!?])\s+|\s(?=\d\)\s)", text)
    return [p.strip() for p in parts if p.strip()]


def untested_fix_claims(answer: str, fixes: Sequence[Fix], tried: set[int], known_results: list[Any], question: str = "") -> list[int]:
    """Fix numbers (1-based) the answer makes claims about although no tool tested them.

    `known_results` are tool results that say nothing about fixes (the closure, the baseline, the proposals themselves).
    Numbers in them, and in the question, do not count as claims.
    """
    known = supplied_numbers(known_results, question)
    claimed: list[int] = []
    for number, fix in enumerate(fixes, start=1):
        pattern = _pattern_for(fix)
        if pattern is None or number in tried:
            continue
        for sentence in sentences(answer):
            if not pattern.search(sentence):
                continue
            for token in numbers_in(sentence):
                if "." not in token and float(token.replace(",", "")) <= 10:
                    continue  # small whole numbers are ignored, as in the grounding check
                if not _matches(token, known):
                    claimed.append(number)
                    break
            if number in claimed:
                break
    return claimed
