"""The data model: plain Python objects that describe a supply chain.

Everything the planning engine needs to know lives in a `Dataset`:
what we make and buy, what goes into what (the bill of materials), what we
have in stock, what is already on its way, and what customers have ordered.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from enum import Enum

from copilot.workdays import WorkCalendar


class ItemKind(str, Enum):
    FINISHED = "finished"        # sold to customers
    SUBASSEMBLY = "subassembly"  # made in-house, used inside finished goods
    RAW = "raw"                  # bought from a supplier


@dataclass(frozen=True)
class Supplier:
    id: str
    name: str
    port: str            # the port its shipments come through
    country: str
    lead_time_days: int  # typical door-to-door time, for reference


@dataclass(frozen=True)
class Item:
    id: str
    name: str
    kind: ItemKind
    lead_time_days: int          # days from placing an order to having the goods
    lot_size: int                # orders are placed in multiples of this
    safety_stock: int            # buffer we never plan to use up
    supplier_id: str | None = None  # only raw materials have a supplier
    ship_mode: str = "sea"          # "sea" goes through the supplier's port; "air" does not
    # "calendar": lead_time_days counts every day. "working": it counts working days on the dataset's calendar.
    lead_time_unit: str = "calendar"
    # Optional plant capacity: a made item uses `hours_per_unit` hours of the work centre `resource_id` for each unit.
    resource_id: str | None = None
    hours_per_unit: float = 0.0
    # Optional second supplier (bought items only). `split_share` is the primary's share of an order (1.0 = never split);
    # orders below `split_min_qty` are never split.
    alternate_supplier_id: str | None = None
    alternate_lead_time_days: int | None = None
    split_share: float = 1.0
    split_min_qty: int = 0


@dataclass(frozen=True)
class Resource:
    """A work centre (a line, a machine group) with a fixed number of hours on each of its working days."""

    id: str
    name: str
    hours_per_day: float
    closed_days: frozenset[date] = frozenset()  # e.g. planned maintenance: no capacity on these days


@dataclass(frozen=True)
class BomLine:
    """One line of the bill of materials: 1 parent needs `qty_per` of a component."""

    parent_id: str
    component_id: str
    qty_per: int


@dataclass(frozen=True)
class CustomerOrder:
    id: str
    customer: str
    item_id: str
    qty: int
    due_date: date


@dataclass(frozen=True)
class ScheduledReceipt:
    """An order already placed and on its way (e.g. an open purchase order)."""

    id: str
    item_id: str
    qty: int
    due_date: date


@dataclass(frozen=True)
class SupplyBlockage:
    """A time window in which sea shipments from some suppliers cannot arrive.

    Anything that would arrive between `start` and `end` (inclusive) is held
    until the day after `end`.
    """

    supplier_ids: frozenset[str]
    start: date
    end: date
    reason: str = ""


@dataclass(frozen=True)
class ItemOverride:
    """A temporary change to how an item is bought, for orders needed within a window.

    For example: "for shipments needed between day 0 and day 9, use air freight".
    Fields left as None keep the item's normal value.
    """

    item_id: str
    start: date
    end: date
    lead_time_days: int | None = None
    ship_mode: str | None = None
    supplier_id: str | None = None
    label: str = ""


@dataclass
class Dataset:
    plan_start: date  # "today" for the planner
    suppliers: dict[str, Supplier]
    items: dict[str, Item]
    bom: list[BomLine]
    inventory: dict[str, int]  # on-hand stock per item
    customer_orders: list[CustomerOrder]
    scheduled_receipts: list[ScheduledReceipt] = field(default_factory=list)
    seed: int | None = None
    # Weekly demand totals for each finished item in the weeks before plan_start,
    # oldest first. Used to train and test forecasting methods.
    weekly_history: dict[str, list[int]] = field(default_factory=dict)
    blockages: list[SupplyBlockage] = field(default_factory=list)
    item_overrides: list[ItemOverride] = field(default_factory=list)
    # Working days and holidays. Only used by items whose lead_time_unit is "working".
    calendar: WorkCalendar | None = None
    # Work centres. A resource's working days follow `calendar` (every day when there is no calendar).
    resources: dict[str, Resource] = field(default_factory=dict)

    # ---- helpers -------------------------------------------------------

    def components_of(self, item_id: str) -> list[BomLine]:
        return [line for line in self.bom if line.parent_id == item_id]

    def validate(self) -> None:
        """Fail early, with a clear message, if the data is inconsistent."""
        for item in self.items.values():
            if item.lot_size <= 0:
                raise ValueError(f"{item.id}: lot_size must be positive")
            if item.lead_time_days < 0:
                raise ValueError(f"{item.id}: lead_time_days cannot be negative")
            if item.safety_stock < 0:
                raise ValueError(f"{item.id}: safety_stock cannot be negative")
            if item.lead_time_unit not in ("calendar", "working"):
                raise ValueError(f"{item.id}: lead_time_unit must be 'calendar' or 'working'")
            if item.hours_per_unit < 0:
                raise ValueError(f"{item.id}: hours_per_unit cannot be negative")
            if item.hours_per_unit > 0 and item.resource_id is None:
                raise ValueError(f"{item.id}: hours_per_unit is set but no resource_id")
            if item.resource_id is not None:
                if item.resource_id not in self.resources:
                    raise ValueError(f"{item.id}: unknown resource {item.resource_id}")
                if item.kind is ItemKind.RAW:
                    raise ValueError(f"{item.id}: a bought item cannot use a plant resource")
            if item.alternate_supplier_id is not None:
                if item.kind is not ItemKind.RAW or item.supplier_id is None:
                    raise ValueError(f"{item.id}: only a bought item with a primary supplier can have an alternate supplier")
                if item.alternate_supplier_id not in self.suppliers:
                    raise ValueError(f"{item.id}: unknown alternate supplier {item.alternate_supplier_id}")
                if item.alternate_supplier_id == item.supplier_id:
                    raise ValueError(f"{item.id}: the alternate supplier must differ from the primary")
                if item.alternate_lead_time_days is None or item.alternate_lead_time_days < 0:
                    raise ValueError(f"{item.id}: an alternate supplier needs a non-negative alternate_lead_time_days")
            if not 0 < item.split_share <= 1:
                raise ValueError(f"{item.id}: split_share must be above 0 and at most 1")
            if item.split_min_qty < 0:
                raise ValueError(f"{item.id}: split_min_qty cannot be negative")
            if item.lead_time_unit == "working" and self.calendar is None:
                raise ValueError(f"{item.id}: a working-day lead time needs a calendar on the dataset")
            if item.supplier_id is not None and item.supplier_id not in self.suppliers:
                raise ValueError(f"{item.id}: unknown supplier {item.supplier_id}")
        for resource in self.resources.values():
            if resource.hours_per_day < 0:
                raise ValueError(f"resource {resource.id}: hours_per_day cannot be negative")
        for line in self.bom:
            if line.parent_id not in self.items or line.component_id not in self.items:
                raise ValueError(f"BOM line references unknown item: {line}")
            if line.qty_per <= 0:
                raise ValueError(f"BOM line quantity must be positive: {line}")
        for item_id, qty in self.inventory.items():
            if item_id not in self.items:
                raise ValueError(f"inventory for unknown item {item_id}")
            if qty < 0:
                raise ValueError(f"negative inventory for {item_id}")
        for order in self.customer_orders:
            if order.item_id not in self.items:
                raise ValueError(f"order {order.id} is for unknown item {order.item_id}")
            if order.qty <= 0:
                raise ValueError(f"order {order.id} has non-positive quantity")
        for receipt in self.scheduled_receipts:
            if receipt.item_id not in self.items:
                raise ValueError(f"receipt {receipt.id} is for unknown item")
            if receipt.qty <= 0:
                raise ValueError(f"receipt {receipt.id} has non-positive quantity")
        for blockage in self.blockages:
            if blockage.end < blockage.start:
                raise ValueError("a blockage cannot end before it starts")
            for supplier_id in blockage.supplier_ids:
                if supplier_id not in self.suppliers:
                    raise ValueError(f"blockage for unknown supplier {supplier_id}")
        for ov in self.item_overrides:
            if ov.item_id not in self.items:
                raise ValueError(f"override for unknown item {ov.item_id}")
            if ov.end < ov.start:
                raise ValueError("an override cannot end before it starts")
            if ov.supplier_id is not None and ov.supplier_id not in self.suppliers:
                raise ValueError(f"override uses unknown supplier {ov.supplier_id}")
        self.low_level_codes()  # also catches loops in the BOM

    def low_level_codes(self) -> dict[str, int]:
        """The lowest BOM level at which each item appears (0 = top level).

        The planning engine processes items in this order, so that by the time it
        plans a component, every parent that needs it has already been planned.
        Raises ValueError if the BOM contains a loop (A needs B needs A).
        """
        parents: dict[str, list[str]] = defaultdict(list)
        for line in self.bom:
            parents[line.component_id].append(line.parent_id)

        memo: dict[str, int] = {}
        visiting: set[str] = set()

        def level(item_id: str) -> int:
            if item_id in memo:
                return memo[item_id]
            if item_id in visiting:
                raise ValueError(f"BOM contains a loop involving {item_id}")
            visiting.add(item_id)
            value = 0 if not parents[item_id] else 1 + max(level(p) for p in parents[item_id])
            visiting.discard(item_id)
            memo[item_id] = value
            return value

        return {item_id: level(item_id) for item_id in self.items}
