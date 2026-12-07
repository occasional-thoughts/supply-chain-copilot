"""The planning engine (MRP: material requirements planning).

The question it answers: given customer orders, stock, and orders already on
their way, what do we need to make or buy, and when, to deliver on time?
And if we cannot deliver on time, which customer orders are late, and why?

How it works, in plain steps
----------------------------
1. Customer orders are the first "requirements" (demand).
2. Items are processed from the top of the bill of materials downwards
   (finished goods, then subassemblies, then raw materials).
3. For each item, requirements are handled in date order. Each one is
   "netted": it takes stock first, then orders already on the way. If that is
   not enough, the engine creates a planned order for the shortfall, rounded
   up to the item's lot size.
4. A planned order is released `lead_time_days` before it is needed. Releasing
   it creates requirements for its components (the BOM explosion), dated at
   that release date.
5. A planned order cannot be released in the past. If its release date has
   already passed, or a component arrives late, the order is late. Lateness is
   passed up the chain to the customer orders that depend on it.

Simplifications (see LIMITATIONS.md): one location, no capacity limits,
single sourcing. Working-day lead times are opt-in per item
(`lead_time_unit`); the default counts calendar days.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import date, timedelta
from math import ceil

from copilot.models import CustomerOrder, Dataset, Item, ItemKind
from copilot.planning.capacity import CapacityBook
from copilot.workdays import WorkCalendar


@dataclass(eq=False)
class PlannedOrder:
    """An order the planner proposes to make or buy."""

    id: str
    item_id: str
    action: str          # "make" or "buy"
    qty: int
    need_date: date      # when the goods are wanted
    release_date: date   # need_date minus lead time: when we should have started
    lead_time_days: int
    # How lead_time_days is counted. With "working", `calendar` says which days count.
    lead_time_unit: str = "calendar"
    calendar: WorkCalendar | None = field(default=None, repr=False)
    # Plant capacity: the work centre this order loads, how many hours, and the shared booking sheet.
    resource_id: str | None = None
    hours: float = 0.0
    capacity_book: CapacityBook | None = field(default=None, repr=False)
    capacity_delay_days: int = 0  # days added because the work centre was busy (set in planning)
    supplier_id: str | None = None  # who a bought order goes to (after any supplier switch or order split)
    # Windows in which this order's shipment cannot arrive (e.g. a closed port).
    blocked_windows: tuple[tuple[date, date], ...] = ()
    # Filled in after planning, once we know what is actually possible:
    start_date: date | None = None    # earliest feasible start
    receipt_date: date | None = None  # earliest feasible arrival
    late_days: int = 0
    # What this order consumes (its components' supply). Not shown in reprs.
    component_requirements: list[_Requirement] = field(default_factory=list, repr=False)
    input_layers: list[SupplyLayer] = field(default_factory=list, repr=False)


@dataclass(eq=False)
class SupplyLayer:
    """A batch of stock of one item that becomes available on a particular date.

    The layers for an item are: on-hand stock, orders already on the way, and
    the planned orders the engine creates. A requirement uses up layers from
    the earliest one first.
    """

    item_id: str
    nominal_date: date        # when the plan assumes it is available
    qty_remaining: int
    source_po: PlannedOrder | None = None  # None for stock and existing receipts
    fixed_date: date | None = None         # actual date, for stock and existing receipts
    seq: int = 0


@dataclass(eq=False)
class _Requirement:
    item_id: str
    qty: int
    date: date
    seq: int
    order_id: str | None = None          # set when it comes from a customer order
    parent_po: PlannedOrder | None = None  # set when it comes from a planned order
    consumed: list[SupplyLayer] = field(default_factory=list)


@dataclass
class OrderResult:
    order: CustomerOrder
    ready_date: date        # earliest feasible date the goods can be ready
    late_days: int
    cause_chain: list[str]  # item ids from the ordered item to the root cause; [] if on time


@dataclass
class PlanResult:
    plan_start: date
    planned_orders: list[PlannedOrder]
    order_results: list[OrderResult]
    below_safety_stock: list[str]
    # Hours actually booked on each work centre and day by the finite-capacity schedule.
    capacity_used: dict[tuple[str, date], float] = field(default_factory=dict)
    # Bought items that had no supplier at all: they are planned, but nothing says who delivers them.
    unsourced_items: list[str] = field(default_factory=list)

    def late_orders(self) -> list[OrderResult]:
        return [r for r in self.order_results if r.late_days > 0]

    def kpis(self) -> dict[str, float | int]:
        total = len(self.order_results)
        late = self.late_orders()
        late_days = sum(r.late_days for r in late)
        return {
            "orders_total": total,
            "orders_late": len(late),
            "on_time_rate": (total - len(late)) / total if total else 1.0,
            "total_late_days": late_days,
            "avg_days_late_when_late": late_days / len(late) if late else 0.0,
            "planned_orders": len(self.planned_orders),
            "late_planned_orders": sum(1 for po in self.planned_orders if po.late_days > 0),
            "items_below_safety_stock": len(self.below_safety_stock),
        }


# --------------------------------------------------------------------------
# The planner
# --------------------------------------------------------------------------


def plan(ds: Dataset, today: date | None = None) -> PlanResult:
    """Run the plan for a dataset and return planned orders and customer-order status."""
    ds.validate()
    today = today or ds.plan_start

    levels = ds.low_level_codes()
    po_counter = itertools.count(1)
    seq_counter = itertools.count(1)

    def windows_for(
        item: Item, mode: str, supplier_id: str | None
    ) -> tuple[tuple[date, date], ...]:
        """Blockage windows that apply to shipments of this item, given how it is shipped."""
        if item.kind is not ItemKind.RAW or mode != "sea" or supplier_id is None:
            return ()
        return tuple(sorted((b.start, b.end) for b in ds.blockages if supplier_id in b.supplier_ids))

    overrides_by_item: dict[str, list] = {}
    for override in ds.item_overrides:
        overrides_by_item.setdefault(override.item_id, []).append(override)

    # Starting supply for each item: stock above the safety buffer, plus open receipts.
    layers: dict[str, list[SupplyLayer]] = {item_id: [] for item_id in ds.items}
    below_safety: list[str] = []
    for item in ds.items.values():
        on_hand = ds.inventory.get(item.id, 0)
        if on_hand < item.safety_stock:
            below_safety.append(item.id)
        usable = max(0, on_hand - item.safety_stock)
        if usable > 0:
            layers[item.id].append(
                SupplyLayer(item.id, today, usable, None, today, next(seq_counter))
            )
    for receipt in ds.scheduled_receipts:
        # A shipment already on its way is held up too if it would land in a blockage.
        receipt_item = ds.items[receipt.item_id]
        arrives = _shift_past_windows(
            receipt.due_date,
            windows_for(receipt_item, receipt_item.ship_mode, receipt_item.supplier_id),
        )
        layers[receipt.item_id].append(
            SupplyLayer(receipt.item_id, arrives, receipt.qty, None, arrives, next(seq_counter))
        )

    # Customer orders are the first requirements.
    requirements: dict[str, list[_Requirement]] = {item_id: [] for item_id in ds.items}
    order_requirements: dict[str, _Requirement] = {}
    for order in ds.customer_orders:
        req = _Requirement(
            order.item_id, order.qty, order.due_date, next(seq_counter), order_id=order.id
        )
        requirements[order.item_id].append(req)
        order_requirements[order.id] = req

    planned_orders: list[PlannedOrder] = []
    book = CapacityBook(ds) if ds.resources else None
    unsourced: set[str] = set()

    # Process items top-down so every requirement exists before its item is planned.
    for item_id in sorted(ds.items, key=lambda i: (levels[i], i)):
        item = ds.items[item_id]
        item_layers = layers[item_id]
        for req in sorted(requirements[item_id], key=lambda r: (r.date, r.seq)):
            # A requirement dated in the past can only be served from what exists now.
            need_date = max(req.date, today)

            # Net against existing supply, earliest layer first.
            remaining = req.qty
            item_layers.sort(key=lambda lyr: (lyr.nominal_date, lyr.seq))
            for layer in item_layers:
                if remaining == 0:
                    break
                if layer.qty_remaining == 0 or layer.nominal_date > need_date:
                    continue
                take = min(layer.qty_remaining, remaining)
                layer.qty_remaining -= take
                remaining -= take
                req.consumed.append(layer)

            # Shortfall: plan an order, rounded up to a whole number of lots.
            if remaining > 0:
                order_qty = ceil(remaining / item.lot_size) * item.lot_size
                # Temporary overrides (e.g. air freight during a closure) apply by need date.
                lead_time, mode, supplier_id = item.lead_time_days, item.ship_mode, item.supplier_id
                for override in overrides_by_item.get(item_id, ()):
                    if override.start <= need_date <= override.end:
                        if override.lead_time_days is not None:
                            lead_time = override.lead_time_days
                        if override.ship_mode is not None:
                            mode = override.ship_mode
                        if override.supplier_id is not None:
                            supplier_id = override.supplier_id
                working = item.lead_time_unit == "working"
                calendar = ds.calendar if working else None

                def release_for(lead: int, need: date = need_date, cal=calendar) -> date:
                    if cal is not None:
                        # Due on a closed day means it must really be ready the working day before.
                        return cal.subtract_working_days(cal.ready_by(need), lead)
                    return need - timedelta(days=lead)

                def landing(
                    lead: int, supplier: str | None, shifted: bool = True,
                    need: date = need_date, cal=calendar, it=item, md=mode,
                ) -> date:
                    """Where a shipment of this lead time would land if released as planned (not before today).

                    With shifted=False, ignore blockages: the date it would land if nothing were closed."""
                    start = max(release_for(lead, need, cal), today)
                    if cal is not None:
                        start = cal.start_on(start)
                        arrival = cal.add_working_days(start, lead)
                    else:
                        arrival = start + timedelta(days=lead)
                    return _shift_past_windows(arrival, windows_for(it, md, supplier)) if shifted else arrival

                # Where the goods come from: normally the one supplier; with an alternate supplier, the split rule decides.
                sources = _choose_sources(item, order_qty, lead_time, supplier_id, landing)
                shortfall_left = remaining
                for part_qty, part_lead, part_supplier in sources:
                    po = PlannedOrder(
                        id=f"PO-{next(po_counter):05d}",
                        item_id=item_id,
                        action="buy" if item.kind is ItemKind.RAW else "make",
                        qty=part_qty,
                        need_date=need_date,
                        release_date=release_for(part_lead),
                        lead_time_days=part_lead,
                        lead_time_unit=item.lead_time_unit,
                        calendar=calendar,
                        resource_id=item.resource_id if book is not None and item.hours_per_unit > 0 else None,
                        hours=part_qty * item.hours_per_unit if book is not None else 0.0,
                        capacity_book=book,
                        blocked_windows=windows_for(item, mode, part_supplier),
                        supplier_id=part_supplier,
                    )
                    planned_orders.append(po)
                    if item.kind is ItemKind.RAW and part_supplier is None:
                        unsourced.add(item_id)
                    used = min(part_qty, shortfall_left)
                    shortfall_left -= used
                    new_layer = SupplyLayer(
                        item_id,
                        need_date,
                        part_qty - used,  # whatever the requirement does not use stays available
                        po,
                        None,
                        next(seq_counter),
                    )
                    item_layers.append(new_layer)
                    if used > 0:
                        req.consumed.append(new_layer)

                    # BOM explosion: this order needs components, at its release date.
                    for line in ds.components_of(item_id):
                        component_req = _Requirement(
                            line.component_id,
                            line.qty_per * part_qty,
                            po.release_date,
                            next(seq_counter),
                            parent_po=po,
                        )
                        requirements[line.component_id].append(component_req)
                        po.component_requirements.append(component_req)

    # Components are netted after their parent order is created, so only now do we
    # know which supply each planned order depends on.
    for po in planned_orders:
        for component_req in po.component_requirements:
            po.input_layers.extend(component_req.consumed)

    # Now work out what is actually feasible, bottom-up through the dependencies. Orders that load a work centre are
    # booked first, earliest need date first, so the more urgent order gets the free hours.
    for po in sorted(planned_orders, key=lambda p: (p.resource_id is None, p.need_date, p.id)):
        _resolve(po, today)

    order_results = []
    for order in ds.customer_orders:
        req = order_requirements[order.id]
        ready = max((_layer_date(layer, today) for layer in req.consumed), default=today)
        late_days = max(0, (ready - order.due_date).days)
        chain: list[str] = []
        if late_days > 0:
            latest = max(req.consumed, key=lambda lyr: _layer_date(lyr, today))
            chain = _trace(latest, today)
        order_results.append(OrderResult(order, ready, late_days, chain))

    return PlanResult(
        ds.plan_start, planned_orders, order_results, sorted(below_safety), dict(book.used) if book is not None else {},
        sorted(unsourced),
    )


def _choose_sources(item: Item, qty: int, lead: int, supplier: str | None, landing) -> list[tuple[int, int, str | None]]:
    """Decide which supplier(s) an order goes to. Returns (quantity, lead time, supplier), earliest arrival first.

    Without an alternate supplier, or when a what-if has switched the supplier, the order goes to the one supplier.
    With an alternate:
    1. If the primary's shipment would land inside a blockage and the alternate would land earlier, all of it goes to the alternate.
    2. Otherwise, if the order is at least `split_min_qty` and the primary's share is below 1, split it by lots: the primary
       gets its share rounded up to whole lots and the alternate the rest.
    3. Otherwise it all goes to the primary.
    """
    alternate = item.alternate_supplier_id
    if item.kind is not ItemKind.RAW or alternate is None or supplier != item.supplier_id:
        return [(qty, lead, supplier)]
    alt_lead = item.alternate_lead_time_days
    assert alt_lead is not None  # validate() guarantees it
    primary_lands = landing(lead, supplier)
    blocked = primary_lands > landing(lead, supplier, shifted=False)
    if blocked and landing(alt_lead, alternate) < primary_lands:
        return [(qty, alt_lead, alternate)]
    if item.split_share < 1.0 and qty >= item.split_min_qty:
        lots = qty // item.lot_size
        primary_lots = min(lots, ceil(lots * item.split_share))
        if 0 < primary_lots < lots:
            parts = [
                (primary_lots * item.lot_size, lead, supplier),
                ((lots - primary_lots) * item.lot_size, alt_lead, alternate),
            ]
            return sorted(parts, key=lambda part: landing(part[1], part[2]))
    return [(qty, lead, supplier)]


def _shift_past_windows(arrival: date, windows: tuple[tuple[date, date], ...]) -> date:
    """If a shipment would arrive during a blockage, it waits until the day after it ends."""
    changed = True
    while changed:
        changed = False
        for start, end in windows:
            if start <= arrival <= end:
                arrival = end + timedelta(days=1)
                changed = True
    return arrival


def _layer_date(layer: SupplyLayer, today: date) -> date:
    """The earliest date this supply can really be available."""
    if layer.source_po is None:
        assert layer.fixed_date is not None
        return layer.fixed_date
    _resolve(layer.source_po, today)
    assert layer.source_po.receipt_date is not None
    return layer.source_po.receipt_date


def _resolve(po: PlannedOrder, today: date) -> None:
    """Work out when a planned order can really start and finish.

    It cannot start before: the date we wanted to release it, today, or the
    moment all the components it needs have arrived.
    """
    if po.receipt_date is not None:
        return
    start = max(po.release_date, today)
    for layer in po.input_layers:
        start = max(start, _layer_date(layer, today))
    if po.calendar is not None:
        start = po.calendar.start_on(start)  # work only begins on a working day
        arrival = po.calendar.add_working_days(start, po.lead_time_days)
    else:
        arrival = start + timedelta(days=po.lead_time_days)
    if po.resource_id is not None and po.capacity_book is not None:
        finish = po.capacity_book.allocate(po.resource_id, start, po.hours)
        if finish > arrival:
            po.capacity_delay_days = (finish - arrival).days
            arrival = finish
    po.start_date = start
    po.receipt_date = _shift_past_windows(arrival, po.blocked_windows)
    po.late_days = max(0, (po.receipt_date - po.need_date).days)


def _trace(layer: SupplyLayer, today: date) -> list[str]:
    """Follow a late supply back to the item that is the root cause."""
    chain = [layer.item_id]
    po = layer.source_po
    if po is None or po.late_days == 0:
        return chain
    binding = max(po.input_layers, key=lambda lyr: _layer_date(lyr, today), default=None)
    if binding is not None and _layer_date(binding, today) > max(po.release_date, today):
        return chain + _trace(binding, today)
    return chain  # late because its own lead time is too long for the time left
