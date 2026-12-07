"""Citations: which tool result each figure in the answer came from.

The model does not write these. They are built by code after the answer is final, by matching every number and id in the
answer against what each tool returned, so a citation cannot be invented. For each figure the answer states, the result is
one of:
* "tool": the number or id appears in one or more tool results (the refs name them);
* "question": it appears in the planner's question (for example the number of days they asked about);
* "derived": it is a difference between two values of the same field in tool results (correct arithmetic on tool numbers, see
  grounding.py); the refs name the results that hold such values;
* "none": nothing supports it. These are the same figures the grounding check reports as ungrounded.

A source is a tool call that supplied at least one figure in the answer, numbered in the order the calls ran.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from copilot.agent.grounding import (
    _KNOWN_ID,
    _matches,
    as_json,
    derived_differences,
    numbers_in,
    question_numbers,
    supplied_numbers,
)


@dataclass(frozen=True)
class Source:
    ref: int                      # 1, 2, 3 ... in the order the tool calls ran
    tool: str
    arguments: dict[str, Any]
    headline: str                 # the tool's one-sentence result, when it has one


@dataclass(frozen=True)
class Figure:
    text: str                     # the number or id as written in the answer
    origin: str                   # "tool", "question", "derived" or "none"
    refs: tuple[int, ...] = ()    # sources that contain it


@dataclass
class Citations:
    sources: list[Source] = field(default_factory=list)
    figures: list[Figure] = field(default_factory=list)

    @property
    def uncited(self) -> list[str]:
        return [f.text for f in self.figures if f.origin == "none"]


@dataclass(frozen=True)
class _Call:
    action: str
    arguments: dict[str, Any]
    result: dict[str, Any]


def _citable(step: Any) -> bool:
    if step.kind == "tool":
        return step.result is not None
    # A refusal from a tool: an error step that names a tool. The loop's own corrections are recorded under "final_answer"
    # and must not count, since they quote the very figures that were wrong.
    return step.kind == "error" and bool(step.action) and step.action != "final_answer" and bool(step.error)


def _as_call(step: Any) -> _Call:
    result = step.result if step.kind == "tool" else {"tool_error": step.error, "headline": f"refused: {step.error}"}
    return _Call(step.action, dict(step.arguments), result or {})


def build_citations(answer: str, steps: list[Any], question: str = "") -> Citations:
    """`steps` are the agent's steps. Tool steps that returned a result can be cited, and so can a tool's refusal message
    (for example "days must be at most 90"): the grounding check already counts those as supplied, and the model really saw them."""
    calls = [_as_call(s) for s in steps if _citable(s)]
    results = [c.result for c in calls]
    haystacks = [as_json(r) for r in results]
    asked = supplied_numbers([], question) + question_numbers(question)

    figures: list[Figure] = []
    used: set[int] = set()  # indexes into calls
    seen: set[str] = set()

    for written in numbers_in(answer):
        if written in seen:
            continue
        seen.add(written)
        value = float(written.replace(",", ""))
        if "." not in written and value <= 10:
            continue  # small whole numbers are ignored everywhere, as in the grounding check
        direct = [i for i, r in enumerate(results) if _matches(written, supplied_numbers([r]))]
        if direct:
            used.update(direct)
            figures.append(Figure(written, "tool", tuple(direct)))  # refs are fixed up below
        elif _matches(written, asked):
            figures.append(Figure(written, "question"))
        else:
            holders = [i for i, r in enumerate(results) if _matches(written, derived_differences([r]))]
            pair = _matches(written, derived_differences(results))
            if holders or pair:
                carriers = holders or list(range(len(results)))
                used.update(carriers)
                figures.append(Figure(written, "derived", tuple(carriers)))
            else:
                figures.append(Figure(written, "none"))

    for token in dict.fromkeys(_KNOWN_ID.findall(answer)):
        direct = [i for i, h in enumerate(haystacks) if re.search(rf"\b{re.escape(token)}\b", h)]
        if direct:
            used.update(direct)
            figures.append(Figure(token, "tool", tuple(direct)))
        elif re.search(rf"\b{re.escape(token)}\b", question):
            figures.append(Figure(token, "question"))
        else:
            figures.append(Figure(token, "none"))

    order = sorted(used)
    ref_of = {index: n for n, index in enumerate(order, start=1)}
    sources = [
        Source(ref_of[i], calls[i].action, dict(calls[i].arguments), str((calls[i].result or {}).get("headline", "")))
        for i in order
    ]
    figures = [Figure(f.text, f.origin, tuple(sorted({ref_of[i] for i in f.refs}))) for f in figures]
    return Citations(sources, figures)
