"""Check what the model asks a tool to do against what the planner actually asked.

Why this exists: the first live evals showed that a small model, told in the prompt not to guess, still guessed.
Asked "What if a port closes?" it invented Chennai for 3 days and answered. Asked for "three weeks" it ran 14 days.
So the rule is enforced in code instead of requested in the prompt:

* the port must be named in the question, otherwise the agent asks which port
* the question must state a duration, otherwise the agent asks how long
* the days must be a duration the question states ("three weeks" means 21), otherwise the tool refuses the call
* a start delay must also come from the question

The text of the question is the only source of truth. This is deliberately strict. It can reject a legitimate
paraphrase (a port called by a nickname, a duration written some unusual way); then the agent asks, which costs the
planner one short reply. It cannot tell whether a number in the question is about something else.
"""

from __future__ import annotations

import re

from copilot.agent.grounding import question_numbers

_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_WORD = "|".join(sorted([*_UNITS, *_TENS], key=len, reverse=True))
_NUMBER = rf"(?:\d+|(?:{_WORD})(?:[\s-](?:{'|'.join(k for k in _UNITS if 0 < _UNITS[k] < 10)}))?)"
_DAYS = re.compile(rf"\b({_NUMBER})[\s-]*days?\b", re.I)


class NeedsClarification(Exception):
    """The question is missing something the tool needs. The message is a question to show the planner."""


def _word_value(text: str) -> float:
    text = text.lower()
    if text.isdigit():
        return float(text)
    total = 0
    for part in re.split(r"[\s-]+", text):
        total += _UNITS.get(part, _TENS.get(part, 0))
    return float(total)


def stated_durations(question: str) -> set[float]:
    """Day counts the question states: "20 day", "ten days", "three weeks" (21), "a fortnight" (14)."""
    found = {_word_value(m.group(1)) for m in _DAYS.finditer(question)}
    return found | set(question_numbers(question))


def check_closure_request(question: str, port: str, days: int, start_in_days: int, known_ports: list[str]) -> None:
    """Raise NeedsClarification if the question lacks a port or a duration, or ValueError if the call disagrees with it."""
    lowered = question.lower()
    port_named = re.search(rf"\b{re.escape(port.lower())}\b", lowered) is not None
    named_ports = [p for p in known_ports if re.search(rf"\b{re.escape(p.lower())}\b", lowered)]
    durations = stated_durations(question)

    missing = []
    if not port_named and not named_ports:
        missing.append("which port is closed")
    if not durations:
        missing.append("how many days it is closed for")
    if missing:
        ports = f" The ports I know are: {', '.join(sorted(known_ports))}." if "which port is closed" in missing else ""
        raise NeedsClarification(
            f"I need a little more information before I can simulate that: please tell me {' and '.join(missing)}.{ports}"
        )

    if not port_named:
        raise ValueError(
            f"the planner's question names {', '.join(named_ports)}, not {port!r}. Use the port the planner named."
        )
    if days not in durations:
        shown = ", ".join(str(int(d)) for d in sorted(durations))
        raise ValueError(
            f"days={days} does not match the planner's question, which states these durations in days: {shown}. "
            "Use the duration the planner gave (convert weeks to days: one week is 7 days)."
        )
    if start_in_days != 0 and start_in_days not in durations:
        raise ValueError(
            f"start_in_days={start_in_days} does not match the question. Use 0 unless the planner said when the closure starts."
        )
