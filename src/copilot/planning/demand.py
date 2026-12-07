"""Demand helpers: how much of each item do we use per day, on average?"""

from __future__ import annotations

from collections import defaultdict

from copilot.models import Dataset


def average_daily_demand(ds: Dataset) -> dict[str, float]:
    """Average units per day of every item, including demand pulled through the BOM.

    Customer orders create demand for finished goods. Each finished good then
    "pulls" demand for its components, and so on down the BOM.
    """
    if not ds.customer_orders:
        return {item_id: 0.0 for item_id in ds.items}

    last_due = max(order.due_date for order in ds.customer_orders)
    horizon_days = max(1, (last_due - ds.plan_start).days + 1)

    demand: dict[str, float] = defaultdict(float)
    for order in ds.customer_orders:
        demand[order.item_id] += order.qty / horizon_days

    # Walk from the top of the BOM downwards, so parents are done before components.
    levels = ds.low_level_codes()
    for item_id in sorted(ds.items, key=lambda i: levels[i]):
        parent_demand = demand.get(item_id, 0.0)
        if parent_demand == 0.0:
            continue
        for line in ds.components_of(item_id):
            demand[line.component_id] += parent_demand * line.qty_per

    return {item_id: demand.get(item_id, 0.0) for item_id in ds.items}
