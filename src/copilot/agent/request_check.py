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


_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|per[\s-]?cent)", re.I)
_CUT_WORDS = re.compile(r"\b(cut|cuts|cutting|reduce|reduced|reduction|trim|trimmed|slash|slashed|lower|lowered|less|down|drop|dropped|decrease|decreased)\b", re.I)
_SLOWER_WORDS = re.compile(r"\b(late|later|slow|slower|slowdown|delay|delayed|delays|behind|longer)\b", re.I)


def stated_percents(question: str) -> set[float]:
    """Percentages the question states: "70%", "70 percent", "30 per cent"."""
    return {float(m.group(1)) for m in _PERCENT.finditer(question)}


def stated_limits(question: str) -> set[float]:
    """Money limits (percent of normal) the question states. "capped at 70%" is 70; "cut by 30%" or "30% less" is 100 - 30 = 70.
    A percentage counts as a cut when a cut word sits just before it or right after it."""
    out: set[float] = set()
    for m in _PERCENT.finditer(question):
        window = question[max(0, m.start() - 30):m.start()] + " " + question[m.end():m.end() + 12]
        out.add(100 - float(m.group(1)) if _CUT_WORDS.search(window) else float(m.group(1)))
    return out


def check_stock_request(question: str, limit_percent: int, extra_days: int, length_days: int, start_in_days: int) -> None:
    """Raise NeedsClarification if the question gives no money limit (or no length for a slowdown), ValueError if the call disagrees with it."""
    limits = stated_limits(question)
    if not limits:
        raise NeedsClarification(
            "I need a little more information before I can advise: please tell me the limit on money tied up in stock, as a percentage of normal (for example 70%)."
        )
    if float(limit_percent) not in limits:
        shown = ", ".join(f"{p:g}%" for p in sorted(limits))
        raise ValueError(
            f"money_limit_percent={limit_percent} does not match the question, which gives a limit of {shown} of normal "
            "(a cut of 30% means a limit of 70%). Use that limit."
        )
    if extra_days:
        if not _SLOWER_WORDS.search(question):
            raise ValueError("the question does not say that deliveries are slower or late, so extra_delivery_days must be 0. A port closure is not a delivery delay: do not turn its days into extra_delivery_days.")
        durations = stated_durations(question)
        if extra_days not in durations:
            shown = ", ".join(str(int(d)) for d in sorted(durations)) or "none"
            raise ValueError(
                f"extra_delivery_days={extra_days} does not match the question, which states these durations in days: {shown}. "
                "Use the delay the planner gave (convert weeks to days: one week is 7 days)."
            )
        if length_days not in durations:
            raise NeedsClarification(
                "I need a little more information before I can advise: please tell me for how many days deliveries are slower."
            )
        if start_in_days != 0 and start_in_days not in durations:
            raise ValueError(f"start_in_days={start_in_days} does not match the question. Use 0 unless the planner said when the slowdown starts.")


_NUMBER_IN_TEXT = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?![\w])")


def stated_numbers(question: str) -> set[float]:
    """Every plain number in the question ("97.5", "20,000"), so a limit the model passes can be checked against what was said."""
    out = set()
    for m in _NUMBER_IN_TEXT.finditer(question):
        try:
            out.add(float(m.group(1).replace(",", "")))
        except ValueError:
            pass
    return out


def check_response_request(question: str, min_on_time_percent: float | None, max_cost: float | None) -> None:
    """A service target or a cost cap that the model passes to the response search must be a number the planner wrote."""
    said = stated_numbers(question)
    if min_on_time_percent is not None and min_on_time_percent not in said:
        raise ValueError(
            f"min_on_time_percent={min_on_time_percent:g} is not a number in the planner's question. Leave it out unless the planner gave a service target."
        )
    if max_cost is not None and max_cost not in said:
        raise ValueError(f"max_cost={max_cost:g} is not a number in the planner's question. Leave it out unless the planner gave a cost limit.")
