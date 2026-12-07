"""The scenario store: a baseline plus a tree of scenarios branching off it.

Rules this module enforces
--------------------------
* The baseline is never modified by creating, editing or planning a scenario.
* A scenario holds only its own changes. Its full dataset is built on demand by
  applying the changes of its parents (root first) and then its own.
* The only way to change the baseline is `commit`, which needs a named approver.
  This is the human-in-the-loop gate: nothing, including a future AI agent,
  should be able to reach the baseline any other way.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable

from copilot.models import Dataset
from copilot.planning import PlanResult, plan
from copilot.scenarios.changes import Change


@dataclass
class Scenario:
    id: str
    name: str
    parent_id: str | None             # None means "branches directly off the baseline"
    changes: list[Change] = field(default_factory=list)
    status: str = "draft"             # "draft" or "committed"
    committed_by: str | None = None
    commit_seq: int | None = None     # order in which scenarios were committed


class ScenarioStore:
    def __init__(self, baseline: Dataset) -> None:
        # The baseline is the raw data (e.g. fresh from the ERP) plus every committed scenario.
        self._raw_baseline = baseline
        self._baseline = baseline
        self._scenarios: dict[str, Scenario] = {}
        self._counter = 0
        self._commit_counter = 0
        self.baseline_version = 1
        self.events: list[dict[str, str]] = []
        self._plans: dict[str | None, PlanResult] = {}

    @classmethod
    def restore(
        cls,
        raw_baseline: Dataset,
        scenarios: list[Scenario],
        events: list[dict[str, str]],
        baseline_version: int,
    ) -> ScenarioStore:
        """Rebuild a store that was saved earlier (for example after a restart)."""
        store = cls(raw_baseline)
        store._scenarios = {sc.id: sc for sc in scenarios}
        store._counter = max((int(sc.id.split("-")[1]) for sc in scenarios), default=0)
        store._commit_counter = max((sc.commit_seq or 0 for sc in scenarios), default=0)
        store.events = list(events)
        store.baseline_version = baseline_version
        store._rebuild_baseline()
        return store

    def _rebuild_baseline(self) -> None:
        """Raw data + committed scenarios, replayed in the order they were committed."""
        ds = self._raw_baseline
        committed = sorted(
            (sc for sc in self._scenarios.values() if sc.status == "committed"),
            key=lambda sc: sc.commit_seq or 0,
        )
        for scenario in committed:
            for change in scenario.changes:
                ds = change.apply(ds)
        self._baseline = ds
        self._plans.clear()

    def replace_raw_baseline(self, raw_baseline: Dataset, by: str = "system") -> None:
        """Swap in fresh source data. Committed scenarios are re-applied on top of it."""
        self._raw_baseline = raw_baseline
        self._rebuild_baseline()
        self.baseline_version += 1
        self.record_event("baseline_refreshed", "-", by)

    # ---- reading ----------------------------------------------------------

    @property
    def baseline(self) -> Dataset:
        return self._baseline

    def get(self, scenario_id: str) -> Scenario:
        try:
            return self._scenarios[scenario_id]
        except KeyError:
            raise KeyError(f"unknown scenario {scenario_id}") from None

    def list(self) -> list[Scenario]:
        return list(self._scenarios.values())

    def chain(self, scenario_id: str) -> list[Scenario]:
        """The scenario and its ancestors, root first."""
        out: list[Scenario] = []
        current: Scenario | None = self.get(scenario_id)
        while current is not None:
            out.append(current)
            current = self._scenarios.get(current.parent_id) if current.parent_id else None
        return list(reversed(out))

    def materialize(self, scenario_id: str | None) -> Dataset:
        """Build the full dataset a scenario describes. Never changes the baseline."""
        ds = self._baseline
        if scenario_id is None:
            return ds
        for scenario in self.chain(scenario_id):
            if scenario.status == "committed":
                continue  # already part of the baseline
            for change in scenario.changes:
                ds = change.apply(ds)
        return ds

    def plan_of(self, scenario_id: str | None = None) -> PlanResult:
        """The plan for the baseline (None) or a scenario. Cached until something changes."""
        if scenario_id not in self._plans:
            self._plans[scenario_id] = plan(self.materialize(scenario_id))
        return self._plans[scenario_id]

    # ---- changing scenarios ----------------------------------------------

    def create(
        self,
        name: str,
        changes: Iterable[Change] = (),
        parent_id: str | None = None,
        by: str = "system",
    ) -> Scenario:
        if parent_id is not None and self.get(parent_id).status == "committed":
            raise ValueError("cannot branch from a scenario that is already committed")
        self._counter += 1
        scenario = Scenario(f"SC-{self._counter:03d}", name, parent_id, list(changes))
        self.materialize_check(scenario)
        self._scenarios[scenario.id] = scenario
        self._plans.clear()
        self.record_event("created", scenario.id, by)
        return scenario

    def add_changes(self, scenario_id: str, changes: Iterable[Change], by: str = "system") -> Scenario:
        scenario = self.get(scenario_id)
        if scenario.status == "committed":
            raise ValueError("a committed scenario cannot be edited")
        previous = list(scenario.changes)
        scenario.changes.extend(changes)
        try:
            self.materialize(scenario_id)  # fail now, not later, if a change does not apply
        except Exception:
            scenario.changes[:] = previous
            raise
        self._plans.clear()
        self.record_event("changed", scenario_id, by)
        return scenario

    def materialize_check(self, scenario: Scenario) -> None:
        """Make sure a new scenario's changes apply cleanly before it is stored."""
        ds = self.materialize(scenario.parent_id)
        for change in scenario.changes:
            ds = change.apply(ds)

    # ---- the approval gate ------------------------------------------------

    def commit(self, scenario_id: str, approved_by: str) -> Dataset:
        """Make a scenario (and the ones it branches from) the new baseline.

        This is the only operation that changes the baseline, and it needs a
        named human approver.
        """
        if not approved_by or not approved_by.strip():
            raise PermissionError("committing to the baseline needs a named approver")
        scenario = self.get(scenario_id)
        if scenario.status == "committed":
            raise ValueError("scenario is already committed")

        committed_chain = [s for s in self.chain(scenario_id) if s.status != "committed"]
        new_baseline = self.materialize(scenario_id)
        committed_ids = {s.id for s in committed_chain}

        self._baseline = new_baseline
        self.baseline_version += 1
        for s in committed_chain:  # root first, so parents get the lower sequence numbers
            self._commit_counter += 1
            s.status = "committed"
            s.committed_by = approved_by
            s.commit_seq = self._commit_counter
        # Scenarios that branched from a committed one now branch from the new baseline.
        for other in self._scenarios.values():
            if other.status == "draft" and other.parent_id in committed_ids:
                other.parent_id = None
        self._plans.clear()
        self.record_event("committed", scenario_id, approved_by)
        return new_baseline

    def record_event(self, event: str, scenario_id: str, by: str, detail: str = "") -> None:
        """Add an entry to the audit log."""
        self.events.append(
            {
                "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "event": event,
                "scenario_id": scenario_id,
                "by": by,
                "detail": detail,
            }
        )
