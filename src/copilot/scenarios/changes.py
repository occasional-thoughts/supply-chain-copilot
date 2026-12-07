"""Changes: the small, named edits a scenario is made of.

A scenario never stores a full copy of the data. It stores a list of changes
(a "diff") that are applied on top of the baseline. Each change takes a
Dataset and returns a NEW Dataset; the original is never modified.

Costs are in made-up "cost units" per unit shipped, to compare options.
They are illustrative, not real prices.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any

from copilot.models import Dataset, Item, ItemKind, ItemOverride, ScheduledReceipt, SupplyBlockage
from copilot.planning.engine import PlanResult


class Change:
    """Base class. Subclasses are frozen dataclasses."""

    def description(self) -> str:
        raise NotImplementedError

    def apply(self, ds: Dataset) -> Dataset:
        raise NotImplementedError

    def cost(self, ds: Dataset, result: PlanResult) -> float:
        """Extra cost of this change, given the dataset it was applied to and its plan."""
        return 0.0

    def to_dict(self) -> dict[str, Any]:
        raise NotImplementedError


def _with_item(ds: Dataset, item_id: str, **fields: Any) -> Dataset:
    if item_id not in ds.items:
        raise ValueError(f"unknown item {item_id}")
    new_items = dict(ds.items)
    new_items[item_id] = replace(ds.items[item_id], **fields)
    return replace(ds, items=new_items)


def _require_raw(ds: Dataset, item_id: str) -> Item:
    if item_id not in ds.items:
        raise ValueError(f"unknown item {item_id}")
    item = ds.items[item_id]
    if item.kind is not ItemKind.RAW:
        raise ValueError(f"{item_id} is not a raw material, so it has no supplier or shipping mode")
    return item


def _bought_qty(
    result: PlanResult, item_ids: set[str], start: date | None = None, end: date | None = None
) -> int:
    """Units bought for these items, optionally only orders needed within [start, end]."""
    return sum(
        po.qty
        for po in result.planned_orders
        if po.item_id in item_ids
        and po.action == "buy"
        and (start is None or po.need_date >= start)
        and (end is None or po.need_date <= end)
    )


@dataclass(frozen=True)
class PortClosure(Change):
    """A port is closed from `start` for `days` days: sea shipments through it wait."""

    port: str
    start: date
    days: int

    def description(self) -> str:
        return f"{self.port} port closed for {self.days} days from {self.start}"

    def apply(self, ds: Dataset) -> Dataset:
        if self.days < 1:
            raise ValueError("a closure must last at least one day")
        ids = frozenset(s.id for s in ds.suppliers.values() if s.port.lower() == self.port.lower())
        if not ids:
            raise ValueError(f"no supplier ships through {self.port}")
        end = self.start + timedelta(days=self.days - 1)
        blockage = SupplyBlockage(ids, self.start, end, f"{self.port} port closed")
        return replace(ds, blockages=[*ds.blockages, blockage])

    def to_dict(self) -> dict[str, Any]:
        return {"type": "PortClosure", "port": self.port, "start": self.start.isoformat(), "days": self.days}

    @staticmethod
    def from_dict(d: dict[str, Any]) -> PortClosure:
        return PortClosure(d["port"], date.fromisoformat(d["start"]), int(d["days"]))


@dataclass(frozen=True)
class SetLeadTime(Change):
    """Change an item's lead time (shorter = expedite, longer = a slower supplier)."""

    item_id: str
    lead_time_days: int
    unit_premium: float = 0.0

    def description(self) -> str:
        return f"{self.item_id} lead time set to {self.lead_time_days} days"

    def apply(self, ds: Dataset) -> Dataset:
        if self.lead_time_days < 0:
            raise ValueError("lead time cannot be negative")
        return _with_item(ds, self.item_id, lead_time_days=self.lead_time_days)

    def cost(self, ds: Dataset, result: PlanResult) -> float:
        return self.unit_premium * _bought_qty(result, {self.item_id}) if self.unit_premium else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "SetLeadTime",
            "item_id": self.item_id,
            "lead_time_days": self.lead_time_days,
            "unit_premium": self.unit_premium,
        }

    @staticmethod
    def from_dict(d: dict[str, Any]) -> SetLeadTime:
        return SetLeadTime(d["item_id"], int(d["lead_time_days"]), float(d.get("unit_premium", 0.0)))


@dataclass(frozen=True)
class AirFreight(Change):
    """Ship raw materials by air for orders needed within a window.

    Faster, costs more, and does not go through any port.
    """

    item_ids: tuple[str, ...]
    lead_time_days: int
    unit_premium: float
    start: date
    end: date

    def description(self) -> str:
        return (
            f"air freight for {len(self.item_ids)} items, {self.lead_time_days}-day lead time, "
            f"for orders needed {self.start} to {self.end}"
        )

    def apply(self, ds: Dataset) -> Dataset:
        for item_id in self.item_ids:
            _require_raw(ds, item_id)
        overrides = [
            ItemOverride(item_id, self.start, self.end, self.lead_time_days, "air", None, "air freight")
            for item_id in self.item_ids
        ]
        return replace(ds, item_overrides=[*ds.item_overrides, *overrides])

    def cost(self, ds: Dataset, result: PlanResult) -> float:
        return self.unit_premium * _bought_qty(result, set(self.item_ids), self.start, self.end)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "AirFreight",
            "item_ids": list(self.item_ids),
            "lead_time_days": self.lead_time_days,
            "unit_premium": self.unit_premium,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
        }

    @staticmethod
    def from_dict(d: dict[str, Any]) -> AirFreight:
        return AirFreight(
            tuple(d["item_ids"]),
            int(d["lead_time_days"]),
            float(d["unit_premium"]),
            date.fromisoformat(d["start"]),
            date.fromisoformat(d["end"]),
        )


@dataclass(frozen=True)
class SwitchSupplier(Change):
    """Buy a raw material from a different supplier, for orders needed within a window."""

    item_id: str
    supplier_id: str
    lead_time_days: int
    unit_premium: float
    start: date
    end: date

    def description(self) -> str:
        return (
            f"{self.item_id} bought from {self.supplier_id} ({self.lead_time_days}-day lead time) "
            f"for orders needed {self.start} to {self.end}"
        )

    def apply(self, ds: Dataset) -> Dataset:
        _require_raw(ds, self.item_id)
        if self.supplier_id not in ds.suppliers:
            raise ValueError(f"unknown supplier {self.supplier_id}")
        override = ItemOverride(
            self.item_id, self.start, self.end, self.lead_time_days, None, self.supplier_id, "alternate supplier"
        )
        return replace(ds, item_overrides=[*ds.item_overrides, override])

    def cost(self, ds: Dataset, result: PlanResult) -> float:
        return self.unit_premium * _bought_qty(result, {self.item_id}, self.start, self.end)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "SwitchSupplier",
            "item_id": self.item_id,
            "supplier_id": self.supplier_id,
            "lead_time_days": self.lead_time_days,
            "unit_premium": self.unit_premium,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
        }

    @staticmethod
    def from_dict(d: dict[str, Any]) -> SwitchSupplier:
        return SwitchSupplier(
            d["item_id"],
            d["supplier_id"],
            int(d["lead_time_days"]),
            float(d["unit_premium"]),
            date.fromisoformat(d["start"]),
            date.fromisoformat(d["end"]),
        )


@dataclass(frozen=True)
class AddStock(Change):
    """Add units to on-hand stock (for example a transfer from another site)."""

    item_id: str
    qty: int

    def description(self) -> str:
        return f"{self.qty} units added to {self.item_id} stock"

    def apply(self, ds: Dataset) -> Dataset:
        if self.item_id not in ds.items:
            raise ValueError(f"unknown item {self.item_id}")
        if self.qty <= 0:
            raise ValueError("quantity must be positive")
        inventory = dict(ds.inventory)
        inventory[self.item_id] = inventory.get(self.item_id, 0) + self.qty
        return replace(ds, inventory=inventory)

    def to_dict(self) -> dict[str, Any]:
        return {"type": "AddStock", "item_id": self.item_id, "qty": self.qty}

    @staticmethod
    def from_dict(d: dict[str, Any]) -> AddStock:
        return AddStock(d["item_id"], int(d["qty"]))


@dataclass(frozen=True)
class ExpediteReceipt(Change):
    """Pull an order that is already on its way forward to an earlier date."""

    receipt_id: str
    new_due_date: date
    unit_premium: float = 0.0

    def description(self) -> str:
        return f"receipt {self.receipt_id} pulled forward to {self.new_due_date}"

    def apply(self, ds: Dataset) -> Dataset:
        found = [r for r in ds.scheduled_receipts if r.id == self.receipt_id]
        if not found:
            raise ValueError(f"unknown receipt {self.receipt_id}")
        if self.new_due_date >= found[0].due_date:
            raise ValueError("expediting must move the receipt earlier")
        receipts = [
            ScheduledReceipt(r.id, r.item_id, r.qty, self.new_due_date) if r.id == self.receipt_id else r
            for r in ds.scheduled_receipts
        ]
        return replace(ds, scheduled_receipts=receipts)

    def cost(self, ds: Dataset, result: PlanResult) -> float:
        qty = sum(r.qty for r in ds.scheduled_receipts if r.id == self.receipt_id)
        return self.unit_premium * qty

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "ExpediteReceipt",
            "receipt_id": self.receipt_id,
            "new_due_date": self.new_due_date.isoformat(),
            "unit_premium": self.unit_premium,
        }

    @staticmethod
    def from_dict(d: dict[str, Any]) -> ExpediteReceipt:
        return ExpediteReceipt(
            d["receipt_id"], date.fromisoformat(d["new_due_date"]), float(d.get("unit_premium", 0.0))
        )


_CHANGE_TYPES = {
    cls.__name__: cls
    for cls in (PortClosure, SetLeadTime, AirFreight, SwitchSupplier, AddStock, ExpediteReceipt)
}


# Sanity limits on the numbers a client can send. Without them a day count of 10**30 overflows the date arithmetic and the
# request ends as a server error instead of a clear message (found by the week 4 abuse tests).
MAX_DAYS = 3650  # ten years
MAX_QTY = 10**9
MAX_PREMIUM = 10**6
MAX_TEXT = 100  # ids and names


def _check_ranges(change: Change) -> None:
    for name, value in vars(change).items():
        if name in ("days", "lead_time_days") and abs(value) > MAX_DAYS:
            raise ValueError(f"{name} must be between 0 and {MAX_DAYS}")
        if name == "qty" and abs(value) > MAX_QTY:
            raise ValueError(f"qty must be at most {MAX_QTY}")
        if name == "unit_premium" and not (0 <= value <= MAX_PREMIUM):  # also rejects nan and infinity
            raise ValueError(f"unit_premium must be between 0 and {MAX_PREMIUM}")
        texts = value if isinstance(value, (tuple, list)) else [value]
        if any(isinstance(t, str) and len(t) > MAX_TEXT for t in texts):
            raise ValueError(f"{name} is too long (at most {MAX_TEXT} characters)")


def change_from_dict(data: dict[str, Any]) -> Change:
    """Rebuild a change from its dict form (used by the API and for saving scenarios)."""
    kind = data.get("type")
    if kind not in _CHANGE_TYPES:
        raise ValueError(f"unknown change type: {kind!r}")
    try:
        change = _CHANGE_TYPES[kind].from_dict(data)  # type: ignore[attr-defined]
    except OverflowError:  # int(float("inf")), a date too large to add to
        raise ValueError("a number in the change is out of range") from None
    _check_ranges(change)
    return change
