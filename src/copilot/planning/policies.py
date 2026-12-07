"""Inventory policies: simple rules for when to reorder and how much to keep."""

from __future__ import annotations

from math import ceil

from copilot.models import Dataset
from copilot.planning.demand import average_daily_demand


def reorder_point(avg_daily_demand: float, lead_time_days: int, safety_stock: int) -> int:
    """Stock level at which a new order should be placed.

    While we wait `lead_time_days` for the order to arrive we will use up
    avg_daily_demand * lead_time_days units. The safety stock is the extra
    cushion in case demand is higher or the order is late.
    """
    return ceil(avg_daily_demand * lead_time_days) + safety_stock


def items_at_or_below_reorder_point(ds: Dataset) -> list[str]:
    """Items whose on-hand stock has already dropped to their reorder point."""
    demand = average_daily_demand(ds)
    flagged = []
    for item in ds.items.values():
        rop = reorder_point(demand[item.id], item.lead_time_days, item.safety_stock)
        if ds.inventory.get(item.id, 0) <= rop:
            flagged.append(item.id)
    return sorted(flagged)
