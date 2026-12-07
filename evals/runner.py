"""Run eval cases against an agent and collect scored results."""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field
from typing import Callable

from copilot.agent import Agent, LLMClient, Toolbox
from copilot.scenarios import ScenarioStore
from evals import truth
from evals.cases import CASES, Case
from evals.checks import Check, Outcome, score

LLMFactory = Callable[[Case], LLMClient]


@dataclass
class CaseResult:
    case: Case
    run: int
    checks: list[Check]
    answer: str
    tool_calls: list[str]
    stopped_because: str
    elapsed: float
    error: str = ""

    @property
    def passed(self) -> bool:
        return not self.error and all(c.passed for c in self.checks)

    @property
    def failed_checks(self) -> list[Check]:
        return [c for c in self.checks if not c.passed]


def run_case(case: Case, llm: LLMClient, run: int = 1) -> CaseResult:
    """Run one case on a brand-new store, so cases cannot affect each other."""
    original = truth.dataset()
    store = ScenarioStore(copy.deepcopy(original))
    agent = Agent(llm, Toolbox(store))
    started = time.time()
    try:
        result = agent.run(case.question)
    except Exception as exc:  # a crash is a failure, never a skipped case
        return CaseResult(case, run, [], "", [], "crashed", time.time() - started, error=f"{type(exc).__name__}: {exc}")
    outcome = Outcome(result, store, original, time.time() - started)
    return CaseResult(case, run, score(case, outcome), result.answer, result.tool_calls, result.stopped_because, outcome.elapsed)


def run_suite(
    llm_factory: LLMFactory,
    cases: list[Case] | None = None,
    runs: int = 1,
    progress: Callable[[CaseResult], None] | None = None,
) -> list[CaseResult]:
    results: list[CaseResult] = []
    for case in cases if cases is not None else CASES:
        for run in range(1, runs + 1):
            result = run_case(case, llm_factory(case), run)
            results.append(result)
            if progress:
                progress(result)
    return results
