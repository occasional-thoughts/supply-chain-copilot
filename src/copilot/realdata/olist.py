"""Olist (Brazilian e-commerce orders): real purchase, dispatch and delivery timestamps, turned into one clean table of deliveries.

Only four of the nine files are read: orders, order items, customers (for the customer's state) and sellers (for the seller's
state). Reviews (free text written by people), payments and the geolocation file are not needed for delivery times and are
deliberately not read. Customer and seller identifiers in the data are already hashed by Olist; nothing here tries to link them to anyone.

What one row of the result means: one ORDER that was delivered, with the days between each step.

    purchase -> approved -> handed to the carrier -> delivered to the customer
                handling_days  transit_days
    total_days = purchase to delivery        promised_days = purchase to the delivery date the shop showed the customer

Nothing is deleted without being counted: every excluded order falls under exactly one named rule (see RULES) and the data quality
report lists how many.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

FILES = {
    "orders": "olist_orders_dataset.csv",
    "items": "olist_order_items_dataset.csv",
    "customers": "olist_customers_dataset.csv",
    "sellers": "olist_sellers_dataset.csv",
}
KNOWN_STATUSES = {"delivered", "shipped", "canceled", "unavailable", "invoiced", "processing", "created", "approved"}
LONG_JOURNEY_DAYS = 120  # kept and flagged, not removed: a long delivery is a real delivery


def to_parquet(raw: Path, out: Path) -> dict[str, int]:
    """Convert the four CSV files to Parquet unchanged (column types are read by DuckDB). Returns the row count of each."""
    out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    counts: dict[str, int] = {}
    for name, filename in FILES.items():
        target = out / f"{name}.parquet"
        con.execute(f"COPY (SELECT * FROM read_csv('{raw / filename}', header=true, sample_size=-1)) TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD)")
        counts[name] = con.execute(f"SELECT count(*) FROM read_parquet('{target}')").fetchone()[0]
    return counts


# ---- cleaning ----------------------------------------------------------------------------------------------------------


@dataclass
class Rule:
    name: str
    action: str
    orders: int
    why: str


@dataclass
class Check:
    name: str
    passed: bool
    detail: str


@dataclass
class DeliveryResult:
    checks: list[Check]
    rules: list[Rule]
    profile: dict
    path: Path
    log: dict = field(default_factory=dict)
    flags: list[Rule] = field(default_factory=list)


class DataContractError(RuntimeError):
    """The files are not what this code expects (a column is missing, order ids repeat...). Stop rather than guess."""


# Orders that are KEPT but have one measurement left empty (counted in the report, see FLAGS).
FLAGS = [
    ("approval missing or after dispatch", "kept; handling_days left empty",
     "o.order_approved_at IS NULL OR o.order_delivered_carrier_date < o.order_approved_at",
     "The approval timestamp is missing or later than the hand-over, so handling time cannot be trusted. Purchase-to-delivery and transit are not affected, so the order stays. These may be late logging rather than errors, which is why they are not removed."),
]

# Each order is given to the FIRST rule it breaks, in this order, so the rule counts add up to the orders removed.
RULES = [
    ("not delivered", "excluded", "o.order_status <> 'delivered'",
     "Cancelled, unavailable or still on the way: there is no delivery time to learn from. (This hides orders that were never delivered, so every delivery-time result here is about orders that DID arrive.)"),
    ("no customer delivery date", "excluded", "o.order_delivered_customer_date IS NULL",
     "Marked delivered but with no delivery timestamp."),
    ("no dispatch date", "excluded", "o.order_delivered_carrier_date IS NULL",
     "The transit step cannot be measured."),
    ("dispatched before purchase", "excluded", "o.order_delivered_carrier_date < o.order_purchase_timestamp",
     "A timestamp error (the parcel cannot leave before the order exists)."),
    ("delivered before dispatch", "excluded", "o.order_delivered_customer_date < o.order_delivered_carrier_date",
     "Steps out of order, so transit would be negative."),
    ("no seller found", "excluded", "o.n_sellers IS NULL",
     "The order has no item row with a known seller, so its route (seller state to customer state) is unknown."),
]


def build_deliveries(parquet: Path, out: Path) -> DeliveryResult:
    """Check the contract, apply RULES, write deliveries.parquet and cleaning_log.json into `out`, return what was done."""
    out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    for name in FILES:
        con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{parquet / (name + '.parquet')}')")
    checks = _check_contract(con)
    failed = [c for c in checks if not c.passed]
    if failed:
        raise DataContractError("; ".join(f"{c.name}: {c.detail}" for c in failed))

    con.execute(
        """CREATE TABLE joined AS
           SELECT o.*, c.customer_state, s.seller_state, s.n_sellers, s.n_items
           FROM orders o
           JOIN customers c USING (customer_id)
           LEFT JOIN (SELECT i.order_id, min(sl.seller_state) AS seller_state, count(DISTINCT i.seller_id) AS n_sellers, count(*) AS n_items
                      FROM items i JOIN sellers sl USING (seller_id) GROUP BY 1) s USING (order_id)"""
    )
    total = con.execute("SELECT count(*) FROM joined").fetchone()[0]

    # Give each order to the first rule it breaks.
    cases = " ".join(f"WHEN {cond} THEN '{name}'" for name, _, cond, _ in RULES)
    con.execute(f"CREATE TABLE tagged AS SELECT o.*, CASE {cases} ELSE NULL END AS broken_rule FROM joined o")
    rules = []
    for name, action, _, why in RULES:
        n = con.execute("SELECT count(*) FROM tagged WHERE broken_rule = ?", [name]).fetchone()[0]
        rules.append(Rule(name, action, n, why))

    flags = []
    for name, action, cond, why in FLAGS:
        flags.append(Rule(name, action, con.execute(f"SELECT count(*) FROM tagged o WHERE broken_rule IS NULL AND ({cond})").fetchone()[0], why))
    target = out / "deliveries.parquet"
    con.execute(
        f"""COPY (
            SELECT order_id,
                   order_purchase_timestamp AS purchase_ts, order_approved_at AS approved_ts,
                   order_delivered_carrier_date AS carrier_ts, order_delivered_customer_date AS delivered_ts,
                   order_estimated_delivery_date AS estimated_ts,
                   customer_state, seller_state, CAST(n_sellers AS INTEGER) AS n_sellers, CAST(n_items AS INTEGER) AS n_items,
                   CASE WHEN order_approved_at IS NOT NULL AND order_delivered_carrier_date >= order_approved_at
                        THEN date_diff('second', order_approved_at, order_delivered_carrier_date) / 86400.0 END AS handling_days,
                   date_diff('second', order_delivered_carrier_date, order_delivered_customer_date) / 86400.0 AS transit_days,
                   date_diff('second', order_purchase_timestamp, order_delivered_customer_date) / 86400.0 AS total_days,
                   date_diff('second', order_purchase_timestamp, order_estimated_delivery_date) / 86400.0 AS promised_days,
                   CAST(order_delivered_customer_date AS DATE) > CAST(order_estimated_delivery_date AS DATE) AS late
            FROM tagged WHERE broken_rule IS NULL ORDER BY order_purchase_timestamp, order_id
        ) TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD)"""
    )
    profile = _profile(con, target, total)
    log = {"orders_in": total, "orders_kept": profile["orders"], "rules": [r.__dict__ for r in rules + flags], "checks": [c.__dict__ for c in checks]}
    (out / "cleaning_log.json").write_text(json.dumps(log, indent=2, default=str))
    return DeliveryResult(checks, rules, profile, target, log, flags)


def _check_contract(con) -> list[Check]:
    checks: list[Check] = []

    def add(name: str, passed: bool, detail: str) -> None:
        checks.append(Check(name, bool(passed), detail))

    cols = {t: {r[0] for r in con.execute(f"DESCRIBE {t}").fetchall()} for t in FILES}
    need = {
        "orders": {"order_id", "customer_id", "order_status", "order_purchase_timestamp", "order_approved_at", "order_delivered_carrier_date", "order_delivered_customer_date", "order_estimated_delivery_date"},
        "items": {"order_id", "seller_id"},
        "customers": {"customer_id", "customer_state"},
        "sellers": {"seller_id", "seller_state"},
    }
    missing = {t: sorted(need[t] - cols[t]) for t in need if need[t] - cols[t]}
    add("expected columns present", not missing, "all present" if not missing else f"missing {missing}")
    if missing:
        return checks  # the later checks would fail with SQL errors
    n, distinct = con.execute("SELECT count(*), count(DISTINCT order_id) FROM orders").fetchone()
    add("order ids are unique", n == distinct, f"{n:,} orders, {distinct:,} distinct ids")
    orphans = con.execute("SELECT count(*) FROM orders o LEFT JOIN customers c USING (customer_id) WHERE c.customer_id IS NULL").fetchone()[0]
    add("every order has a customer", orphans == 0, f"{orphans:,} orders without a customer row")
    unknown = {r[0] for r in con.execute("SELECT DISTINCT order_status FROM orders").fetchall()} - KNOWN_STATUSES
    add("order statuses are the known ones", not unknown, "all known" if not unknown else f"unknown: {sorted(unknown)}")
    nulls = con.execute("SELECT count(*) FROM orders WHERE order_purchase_timestamp IS NULL OR order_estimated_delivery_date IS NULL").fetchone()[0]
    add("purchase and promised dates are always present", nulls == 0, f"{nulls:,} orders missing one")
    bad_state = con.execute("SELECT count(*) FROM customers WHERE customer_state IS NULL OR length(customer_state) <> 2").fetchone()[0]
    add("customer states are two-letter codes", bad_state == 0, f"{bad_state:,} customers with a missing or odd state")
    return checks


def _profile(con, target: Path, total: int) -> dict:
    q = lambda sql: con.execute(sql).fetchone()  # noqa: E731
    src = f"read_parquet('{target}')"
    orders, first, last, late = q(f"SELECT count(*), min(purchase_ts), max(purchase_ts), avg(late::INT) FROM {src}")
    multi = q(f"SELECT count(*) FROM {src} WHERE n_sellers > 1")[0]
    long_ = q(f"SELECT count(*) FROM {src} WHERE total_days > {LONG_JOURNEY_DAYS}")[0]
    med = q(f"SELECT median(handling_days), median(transit_days), median(total_days), median(promised_days), quantile_cont(total_days, 0.95) FROM {src}")
    routes = q(f"SELECT count(*), sum(CASE WHEN k >= 30 THEN 1 ELSE 0 END) FROM (SELECT seller_state, customer_state, count(*) k FROM {src} WHERE n_sellers = 1 GROUP BY 1, 2)")
    return {
        "orders_in": total, "orders": orders, "first_purchase": str(first)[:10], "last_purchase": str(last)[:10], "late_rate": round(late, 4),
        "multi_seller_orders": multi, "long_journeys": long_,
        "median_handling_days": round(med[0], 1), "median_transit_days": round(med[1], 1), "median_total_days": round(med[2], 1),
        "median_promised_days": round(med[3], 1), "p95_total_days": round(med[4], 1),
        "routes": routes[0], "routes_30plus": routes[1],
    }


def render_report(result: DeliveryResult) -> str:
    p = result.profile
    n = lambda x: f"{x:,}"  # noqa: E731
    removed = p["orders_in"] - p["orders"]
    return "\n".join([
        "# Olist data quality report",
        "",
        "Source: Olist Brazilian E-Commerce Public Dataset (Kaggle; CC BY-NC-SA 4.0). Generated by `scripts/olist_build.py`; do not edit by hand.",
        f"Orders placed {p['first_purchase']} to {p['last_purchase']}. {n(p['orders_in'])} orders in the files, {n(p['orders'])} kept as delivered orders with a usable timeline ({n(removed)} excluded).",
        "",
        "## 1. Is the data well formed?",
        "",
        "| Check | Result | Detail |",
        "|---|---|---|",
        *[f"| {c.name} | {'pass' if c.passed else 'FAIL'} | {c.detail} |" for c in result.checks],
        "",
        "## 2. Which orders were excluded, and why",
        "",
        "Each order is counted under the first rule it breaks, so the rows add up to the total excluded.",
        "",
        "| Rule | Action | Orders | Why |",
        "|---|---|---|---|",
        *[f"| {r.name} | {r.action} | {n(r.orders)} | {r.why} |" for r in result.rules],
        f"| **Total excluded** | | **{n(sum(r.orders for r in result.rules))}** | |",
        "",
        "Kept, but with a note:",
        "",
        "| Rule | Action | Orders | Why |",
        "|---|---|---|---|",
        *[f"| {r.name} | {r.action} | {n(r.orders)} | {r.why} |" for r in result.flags],
        "",
        "## 3. What the kept orders look like",
        "",
        f"- Median days: handling {p['median_handling_days']} (approval to hand-over, where measurable), transit {p['median_transit_days']} (hand-over to customer), total {p['median_total_days']} (purchase to customer). 95% of orders arrived within {p['p95_total_days']} days.",
        f"- Median delivery date promised to the customer: {p['median_promised_days']} days after purchase. Share delivered after the promised date: {p['late_rate'] * 100:.1f}%.",
        f"- {n(p['multi_seller_orders'])} orders came from more than one seller (kept, but left out of route analysis: their route is ambiguous).",
        f"- {n(p['long_journeys'])} orders took more than {LONG_JOURNEY_DAYS} days (kept and flagged: they happened).",
        f"- {n(p['routes'])} seller-state to customer-state routes among single-seller orders; {n(p['routes_30plus'])} have at least 30 orders.",
        "",
        "## 4. What this data cannot tell you",
        "",
        "- Only orders that were delivered are here. Orders that were lost, cancelled or are still unaccounted for are excluded, so any on-time rate computed from this table is higher than the shop's true on-time rate.",
        "- The data ends in 2018. Nothing here says anything about Brazilian delivery today.",
        "- It is parcel e-commerce, not manufacturing supply chains. Use it for how delivery times behave (spread, slow periods, how well a promise holds), not as a model of a factory's inbound shipments.",
        "- Timestamps are as recorded by the shop and the carrier; their accuracy is not known. The cleaning rules remove only those that are impossible, not those that are merely odd.",
        "",
    ])
