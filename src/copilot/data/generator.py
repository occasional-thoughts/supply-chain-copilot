"""Synthetic data generator.

Builds a believable but entirely made-up supply chain: suppliers at different
ports, 200 items in a three-level bill of materials, seasonal customer demand
with noise, starting stock and a few open purchase orders.

Everything is driven by a seed, so the same seed always gives the same data.
This data is synthetic. Do not describe it as real in any write-up.
"""

from __future__ import annotations

import math
import random
from dataclasses import replace
from datetime import date, timedelta
from math import ceil

from copilot.models import (
    BomLine,
    CustomerOrder,
    Dataset,
    Item,
    ItemKind,
    ScheduledReceipt,
    Supplier,
)
from copilot.planning.demand import average_daily_demand

# (port, country, typical door-to-door days). Chennai appears three times on
# purpose, so a Chennai disruption affects a meaningful share of the network.
_SUPPLIER_SITES = [
    ("Chennai", "India", 12),
    ("Chennai", "India", 15),
    ("Chennai", "India", 10),
    ("Mumbai", "India", 9),
    ("Mundra", "India", 11),
    ("Colombo", "Sri Lanka", 14),
    ("Singapore", "Singapore", 18),
    ("Shanghai", "China", 24),
    ("Shenzhen", "China", 26),
    ("Busan", "South Korea", 28),
    ("Rotterdam", "Netherlands", 35),
    ("Los Angeles", "USA", 42),
]

_COVER_DAYS_FOR_SAFETY_STOCK = {
    ItemKind.FINISHED: 3,
    ItemKind.SUBASSEMBLY: 4,
    ItemKind.RAW: 7,
}


def generate_dataset(
    seed: int = 42,
    n_finished: int = 40,
    n_subassemblies: int = 40,
    n_raw: int = 120,
    horizon_weeks: int = 26,
    plan_start: date = date(2027, 1, 4),
    history_weeks: int = 156,
    real_demand=None,
) -> Dataset:
    """`real_demand` (a copilot.realdata.mapping.RealDemand) replaces the synthetic demand history and customer orders with
    real ones. Suppliers, items, the bill of materials, stock and purchase orders stay synthetic and come out the same as
    without it, because the random stream is consumed identically."""
    rng = random.Random(seed)

    suppliers = _make_suppliers(rng)
    items = _make_items(rng, suppliers, n_finished, n_subassemblies, n_raw)
    bom = _make_bom(rng, items)
    orders, base_per_day, phase = _make_orders(rng, items, horizon_weeks, plan_start)
    # Separate random stream, so adding history never changes the orders above.
    history = _make_history(random.Random(f"{seed}-history"), base_per_day, phase, history_weeks)
    if real_demand is not None:
        if len(real_demand.series_ids) != n_finished:
            raise ValueError(f"real demand has {len(real_demand.series_ids)} series but there are {n_finished} finished products")
        from copilot.realdata.mapping import orders_from_real_demand  # local import: the data package is optional

        orders = orders_from_real_demand(real_demand, plan_start)
        history = {f"FG-{n:03d}": list(h) for n, h in enumerate(real_demand.history, start=1)}
    receipts: list[ScheduledReceipt] = []

    # First pass with empty stock, only to learn how much of each item we use per day.
    draft = Dataset(
        plan_start=plan_start,
        suppliers=suppliers,
        items=items,
        bom=bom,
        inventory={item_id: 0 for item_id in items},
        customer_orders=orders,
        scheduled_receipts=receipts,
        seed=seed,
        weekly_history=history,
    )
    daily = average_daily_demand(draft)

    # Safety stock = a few days of demand; starting stock = lead time plus a margin.
    sized: dict[str, Item] = {}
    inventory: dict[str, int] = {}
    for item in items.values():
        per_day = daily[item.id]
        safety = ceil(per_day * _COVER_DAYS_FOR_SAFETY_STOCK[item.kind])
        sized[item.id] = replace(item, safety_stock=safety)
        cover_days = item.lead_time_days + rng.randint(3, 10)
        inventory[item.id] = ceil(per_day * cover_days)

    # Some raw materials already have an order on the way.
    for item in sized.values():
        if item.kind is ItemKind.RAW and rng.random() < 0.2:
            receipts.append(
                ScheduledReceipt(
                    id=f"RCPT-{len(receipts) + 1:04d}",
                    item_id=item.id,
                    qty=item.lot_size * rng.randint(1, 3),
                    due_date=plan_start + timedelta(days=rng.randint(3, 20)),
                )
            )

    ds = Dataset(
        plan_start=plan_start,
        suppliers=suppliers,
        items=sized,
        bom=bom,
        inventory=inventory,
        customer_orders=orders,
        scheduled_receipts=receipts,
        seed=seed,
        weekly_history=history,
    )
    ds.validate()
    return ds


def _make_suppliers(rng: random.Random) -> dict[str, Supplier]:
    suppliers = {}
    for index, (port, country, days) in enumerate(_SUPPLIER_SITES, start=1):
        supplier_id = f"SUP-{index:02d}"
        suppliers[supplier_id] = Supplier(
            id=supplier_id,
            name=f"Supplier {index:02d}",
            port=port,
            country=country,
            lead_time_days=days,
        )
    return suppliers


def _make_items(
    rng: random.Random,
    suppliers: dict[str, Supplier],
    n_finished: int,
    n_subassemblies: int,
    n_raw: int,
) -> dict[str, Item]:
    items: dict[str, Item] = {}
    for n in range(1, n_finished + 1):
        item_id = f"FG-{n:03d}"
        items[item_id] = Item(
            id=item_id,
            name=f"Finished product {n:03d}",
            kind=ItemKind.FINISHED,
            lead_time_days=rng.randint(3, 7),
            lot_size=rng.choice([5, 10]),
            safety_stock=0,
        )
    for n in range(1, n_subassemblies + 1):
        item_id = f"SA-{n:03d}"
        items[item_id] = Item(
            id=item_id,
            name=f"Subassembly {n:03d}",
            kind=ItemKind.SUBASSEMBLY,
            lead_time_days=rng.randint(2, 6),
            lot_size=rng.choice([10, 20, 25]),
            safety_stock=0,
        )
    supplier_ids = list(suppliers)
    for n in range(1, n_raw + 1):
        item_id = f"RM-{n:03d}"
        supplier = suppliers[rng.choice(supplier_ids)]
        items[item_id] = Item(
            id=item_id,
            name=f"Raw material {n:03d}",
            kind=ItemKind.RAW,
            lead_time_days=max(5, supplier.lead_time_days + rng.randint(-2, 4)),
            lot_size=rng.choice([25, 50, 100]),
            safety_stock=0,
            supplier_id=supplier.id,
        )
    return items


def _make_bom(rng: random.Random, items: dict[str, Item]) -> list[BomLine]:
    finished = [i for i in items.values() if i.kind is ItemKind.FINISHED]
    subs = [i for i in items.values() if i.kind is ItemKind.SUBASSEMBLY]
    raws = [i for i in items.values() if i.kind is ItemKind.RAW]

    lines: dict[tuple[str, str], int] = {}

    def add(parent: Item, component: Item, qty: int) -> None:
        lines[(parent.id, component.id)] = qty

    for fg in finished:
        for sub in rng.sample(subs, rng.randint(2, 3)):
            add(fg, sub, rng.randint(1, 2))
        for raw in rng.sample(raws, rng.randint(1, 2)):
            add(fg, raw, rng.randint(1, 4))
    for sub in subs:
        for raw in rng.sample(raws, rng.randint(2, 4)):
            add(sub, raw, rng.randint(1, 6))

    # Make sure nothing is orphaned: every subassembly and raw material is used somewhere.
    used = {component for (_, component) in lines}
    for sub in subs:
        if sub.id not in used:
            add(rng.choice(finished), sub, 1)
    used = {component for (_, component) in lines}
    for raw in raws:
        if raw.id not in used:
            add(rng.choice(subs), raw, rng.randint(1, 4))

    return [BomLine(parent, component, qty) for (parent, component), qty in sorted(lines.items())]


def _season(week: int, phase: float) -> float:
    """Seasonal multiplier for a week: demand swings about 25% up and down over a year."""
    return 1 + 0.25 * math.sin(2 * math.pi * (week + phase) / 52)


def _make_orders(
    rng: random.Random,
    items: dict[str, Item],
    horizon_weeks: int,
    plan_start: date,
) -> tuple[list[CustomerOrder], dict[str, float], float]:
    """Returns the orders, plus each finished item's base demand per day and the season phase."""
    customers = [f"Customer {n:02d}" for n in range(1, 26)]
    phase = rng.uniform(0, 52)
    orders: list[CustomerOrder] = []
    base_by_item: dict[str, float] = {}
    counter = 0
    for item in items.values():
        if item.kind is not ItemKind.FINISHED:
            continue
        base_per_day = rng.uniform(1.5, 12.0)
        base_by_item[item.id] = base_per_day
        for week in range(horizon_weeks):
            season = _season(week, phase)
            weekly_total = base_per_day * 7 * season
            n_orders = rng.choice([1, 2, 2, 3])
            for _ in range(n_orders):
                noise = rng.lognormvariate(0, 0.25)  # random variation around the average
                qty = max(1, round(weekly_total / n_orders * noise))
                due = plan_start + timedelta(days=7 * week + rng.randint(0, 6))
                due = max(due, plan_start + timedelta(days=5))
                counter += 1
                orders.append(
                    CustomerOrder(
                        id=f"SO-{counter:05d}",
                        customer=rng.choice(customers),
                        item_id=item.id,
                        qty=qty,
                        due_date=due,
                    )
                )
    orders.sort(key=lambda o: (o.due_date, o.id))
    return orders, base_by_item, phase


def _make_history(
    rng: random.Random,
    base_per_day: dict[str, float],
    phase: float,
    history_weeks: int,
) -> dict[str, list[int]]:
    """Weekly demand for the weeks before the plan starts.

    Built the same way as the future orders (same seasonal wave, same noise), so
    the past and the future look alike. That is a strong assumption real data
    would not satisfy, so forecast accuracy on this data is flattering.
    """
    history: dict[str, list[int]] = {}
    for item_id, base in base_per_day.items():
        weeks = []
        for week in range(-history_weeks, 0):
            weekly_total = base * 7 * _season(week, phase)
            n_orders = rng.choice([1, 2, 2, 3])
            total = 0
            for _ in range(n_orders):
                noise = rng.lognormvariate(0, 0.25)
                total += max(1, round(weekly_total / n_orders * noise))
            weeks.append(total)
        history[item_id] = weeks
    return history
