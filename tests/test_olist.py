"""Tests for the Olist tools (V2 week 6), on small tables written for these tests.

Every table here is a FIXTURE. None of it is Olist data and none of it says anything about Olist. A separate test runs the
tools on the real files only if they are present and COPILOT_REAL_DATA_TESTS=1 is set.
"""

from __future__ import annotations

import os

import numpy as np
import pandas as pd
import pytest

from copilot.realdata import episodes as E
from copilot.realdata import olist
from copilot.realdata import promises as P
from copilot.realdata.paths import olist_parquet, olist_raw

# ---- the cleaning step --------------------------------------------------------------------------------------------------

ORDER_COLS = "order_id,customer_id,order_status,order_purchase_timestamp,order_approved_at,order_delivered_carrier_date,order_delivered_customer_date,order_estimated_delivery_date"
#  id, status, purchase, approved, carrier, delivered, estimated
ORDERS = [
    ("good", "delivered", "2018-01-01 10:00:00", "2018-01-01 12:00:00", "2018-01-03 10:00:00", "2018-01-08 10:00:00", "2018-01-20 00:00:00"),
    ("late", "delivered", "2018-01-01 10:00:00", "2018-01-01 12:00:00", "2018-01-03 10:00:00", "2018-01-25 10:00:00", "2018-01-20 00:00:00"),
    ("cancelled", "canceled", "2018-01-01 10:00:00", "2018-01-01 12:00:00", "", "", "2018-01-20 00:00:00"),
    ("no_delivery_date", "delivered", "2018-01-01 10:00:00", "2018-01-01 12:00:00", "2018-01-03 10:00:00", "", "2018-01-20 00:00:00"),
    ("no_carrier_date", "delivered", "2018-01-01 10:00:00", "2018-01-01 12:00:00", "", "2018-01-08 10:00:00", "2018-01-20 00:00:00"),
    ("carrier_before_purchase", "delivered", "2018-01-05 10:00:00", "2018-01-05 12:00:00", "2018-01-02 10:00:00", "2018-01-08 10:00:00", "2018-01-20 00:00:00"),
    ("delivered_before_carrier", "delivered", "2018-01-01 10:00:00", "2018-01-01 12:00:00", "2018-01-09 10:00:00", "2018-01-08 10:00:00", "2018-01-20 00:00:00"),
    ("approved_after_carrier", "delivered", "2018-01-01 10:00:00", "2018-01-04 12:00:00", "2018-01-03 10:00:00", "2018-01-08 10:00:00", "2018-01-20 00:00:00"),
    ("approval_missing", "delivered", "2018-01-01 10:00:00", "", "2018-01-03 10:00:00", "2018-01-08 10:00:00", "2018-01-20 00:00:00"),
    ("two_sellers", "delivered", "2018-01-01 10:00:00", "2018-01-01 12:00:00", "2018-01-03 10:00:00", "2018-01-08 10:00:00", "2018-01-20 00:00:00"),
    ("no_items", "delivered", "2018-01-01 10:00:00", "2018-01-01 12:00:00", "2018-01-03 10:00:00", "2018-01-08 10:00:00", "2018-01-20 00:00:00"),
]


def write_raw(raw, orders=ORDERS, drop_column=None):
    raw.mkdir(parents=True, exist_ok=True)
    header = ORDER_COLS if drop_column is None else ",".join(c for c in ORDER_COLS.split(",") if c != drop_column)
    keep = [i for i, c in enumerate(ORDER_COLS.split(",")) if c != drop_column]
    rows = []
    for oid, status, *times in orders:
        full = [oid, "c_" + oid, status, *times]
        rows.append(",".join(full[i] for i in keep))
    (raw / olist.FILES["orders"]).write_text(header + "\n" + "\n".join(rows) + "\n")
    items = ["order_id,order_item_id,product_id,seller_id,shipping_limit_date,price,freight_value"]
    for oid, *_ in orders:
        if oid == "no_items":
            continue
        items.append(f"{oid},1,p1,s_sp,2018-01-02 00:00:00,10.0,1.0")
        if oid == "two_sellers":
            items.append(f"{oid},2,p2,s_rj,2018-01-02 00:00:00,10.0,1.0")
    (raw / olist.FILES["items"]).write_text("\n".join(items) + "\n")
    (raw / olist.FILES["customers"]).write_text("customer_id,customer_unique_id,customer_zip_code_prefix,customer_city,customer_state\n" + "\n".join(f"c_{o[0]},u_{o[0]},01000,x,MG" for o in orders) + "\n")
    (raw / olist.FILES["sellers"]).write_text("seller_id,seller_zip_code_prefix,seller_city,seller_state\ns_sp,01000,x,SP\ns_rj,02000,y,RJ\n")


def build(tmp_path, **kw):
    raw, pq, out = tmp_path / "raw", tmp_path / "pq", tmp_path / "out"
    write_raw(raw, **kw)
    olist.to_parquet(raw, pq)
    return olist.build_deliveries(pq, out), out


def test_every_order_is_counted_under_exactly_one_rule_and_kept_orders_are_the_rest(tmp_path):
    result, out = build(tmp_path)
    counts = {r.name: r.orders for r in result.rules}
    assert counts == {"not delivered": 1, "no customer delivery date": 1, "no dispatch date": 1, "dispatched before purchase": 1, "delivered before dispatch": 1, "no seller found": 1}
    assert result.profile["orders_in"] == len(ORDERS)
    assert result.profile["orders"] == len(ORDERS) - sum(counts.values())
    kept = pd.read_parquet(result.path)
    assert set(kept["order_id"]) == {"good", "late", "approved_after_carrier", "approval_missing", "two_sellers"}


def test_the_timeline_days_are_computed_from_the_timestamps(tmp_path):
    result, _ = build(tmp_path)
    row = pd.read_parquet(result.path).set_index("order_id").loc["good"]
    assert row["handling_days"] == pytest.approx(46 / 24)  # approved 01-01 12:00 -> carrier 01-03 10:00
    assert row["transit_days"] == pytest.approx(5.0)
    assert row["total_days"] == pytest.approx(7.0)
    assert row["promised_days"] == pytest.approx(18 + 14 / 24)  # purchase 01-01 10:00 -> promised 01-20 00:00
    assert not row["late"]


def test_late_means_delivered_on_a_later_calendar_day_than_the_promised_date(tmp_path):
    result, _ = build(tmp_path)
    late = pd.read_parquet(result.path).set_index("order_id")["late"]
    assert bool(late["late"]) and not bool(late["good"])


def test_suspect_handling_times_are_left_empty_but_the_order_is_kept(tmp_path):
    result, _ = build(tmp_path)
    kept = pd.read_parquet(result.path).set_index("order_id")
    assert pd.isna(kept.loc["approved_after_carrier", "handling_days"]) and pd.isna(kept.loc["approval_missing", "handling_days"])
    assert kept.loc["approved_after_carrier", "total_days"] == pytest.approx(7.0)
    assert not pd.isna(kept.loc["approved_after_carrier", "transit_days"])
    assert {f.name: f.orders for f in result.flags} == {"approval missing or after dispatch": 2}


def test_a_multi_seller_order_is_kept_and_marked(tmp_path):
    result, _ = build(tmp_path)
    kept = pd.read_parquet(result.path).set_index("order_id")
    assert kept.loc["two_sellers", "n_sellers"] == 2 and kept.loc["good", "n_sellers"] == 1
    assert kept.loc["good", "seller_state"] == "SP" and kept.loc["good", "customer_state"] == "MG"


@pytest.mark.parametrize("problem", ["duplicate", "missing_column", "unknown_status"])
def test_files_that_break_the_contract_stop_the_run(tmp_path, problem):
    raw, pq = tmp_path / "raw", tmp_path / "pq"
    if problem == "duplicate":
        write_raw(raw, ORDERS + [ORDERS[0]])
    elif problem == "missing_column":
        write_raw(raw, drop_column="order_estimated_delivery_date")
    else:
        write_raw(raw, [("x", "teleported", *ORDERS[0][2:])])
    olist.to_parquet(raw, pq)
    with pytest.raises(olist.DataContractError):
        olist.build_deliveries(pq, tmp_path / "out")


def test_the_report_has_counts_and_no_order_ids(tmp_path):
    result, _ = build(tmp_path)
    text = olist.render_report(result)
    assert "not delivered" in text and "Total excluded" in text
    assert not any(o[0] in text for o in ORDERS if "_" in o[0])  # no row-level identifiers
    assert "c_good" not in text and "s_sp" not in text


# ---- delivery promises ---------------------------------------------------------------------------------------------------


def deliveries(rows):
    """rows: (purchase 'YYYY-MM-DD', total_days, route 'SP>MG', promised_days, n_sellers)."""
    out = []
    for i, (purchase, total, route, promised, n_sellers) in enumerate(rows):
        p = pd.Timestamp(purchase)
        seller, customer = route.split(">")
        out.append(dict(order_id=f"o{i}", purchase_ts=p, delivered_ts=p + pd.Timedelta(days=total), estimated_ts=p + pd.Timedelta(days=promised),
                        customer_state=customer, seller_state=seller, n_sellers=n_sellers, total_days=float(total), promised_days=float(promised),
                        transit_days=float(total) - 1, late=total > promised))
    return pd.DataFrame(out)


def history(days_2017=10, days_2018=10, per_day=2, route="SP>MG"):
    """Two orders a day for 2017 and for 2018 up to the end of August, each taking a fixed number of days."""
    rows = []
    for d in pd.date_range("2017-06-01", "2017-12-31"):
        rows += [(str(d.date()), days_2017, route, 20, 1)] * per_day
    for d in pd.date_range("2018-01-01", "2018-08-31"):
        rows += [(str(d.date()), days_2018, route, 20, 1)] * per_day
    return deliveries(rows)


def test_a_rolling_promise_does_not_depend_on_anything_delivered_after_the_order_was_placed():
    df = history(days_2017=10, days_2018=12)
    base = P.rolling_promise(df, 0.9).days
    future = df["delivered_ts"] >= pd.Timestamp("2018-05-01")
    changed = df.copy()
    changed.loc[future, "total_days"] = 90.0  # wreck the recorded time of every order delivered from May on (when it was delivered stays the same)
    after = P.rolling_promise(changed, 0.9).days
    cutoff_orders = df.index[df["purchase_ts"] < pd.Timestamp("2018-05-01")]  # these were placed before any wrecked order was delivered
    assert (base.loc[base.index.intersection(cutoff_orders)] == after.loc[after.index.intersection(cutoff_orders)]).all()
    assert (base != after).any()  # and the wrecking did change the later promises, so the test could have failed


def test_a_rolling_promise_follows_a_slowdown_only_after_slow_parcels_have_arrived():
    df = history(days_2017=10, days_2018=10)
    slow = df["purchase_ts"] >= pd.Timestamp("2018-03-01")
    df.loc[slow, "total_days"] = 30.0
    df.loc[slow, "delivered_ts"] = df.loc[slow, "purchase_ts"] + pd.Timedelta(days=30)
    days = P.rolling_promise(df, 0.9).days
    purchase = df.loc[days.index, "purchase_ts"]
    assert days[purchase == pd.Timestamp("2018-03-05")].max() == 10  # slow orders from 1 March are not delivered yet
    assert days[purchase == pd.Timestamp("2018-04-20")].min() == 30  # by now the window is full of them


def test_static_promise_learns_only_from_orders_delivered_before_the_test_period():
    df = history(days_2017=10, days_2018=40)
    assert set(P.static_promise(df, 0.9).days) == {10.0}


def test_a_small_route_falls_back_to_its_state_then_to_everyone():
    rows = [(str(d.date()), 10, "SP>MG", 20, 1) for d in pd.date_range("2017-06-01", "2017-12-31") for _ in range(2)]
    rows += [(str(d.date()), 14, "RJ>MG", 20, 1) for d in pd.date_range("2017-12-01", "2017-12-05")]  # only 5 orders on this route
    rows += [("2018-02-01", 10, "RJ>MG", 20, 1), ("2018-02-01", 10, "PR>RS", 20, 1)]  # test orders on the small route and on an unseen one
    df = deliveries(rows)
    p = P.static_promise(df, 0.9)
    levels = dict(zip(df.loc[p.days.index, "seller_state"] + ">" + df.loc[p.days.index, "customer_state"], p.level))
    assert levels["RJ>MG"] == "state" and levels["PR>RS"] == "all"


def test_multi_seller_orders_are_left_out_of_the_promise_tests():
    rows = [("2018-02-01", 10, "SP>MG", 20, 1), ("2018-02-01", 10, "SP>MG", 20, 2)]
    assert len(P.test_orders(deliveries(rows))) == 1


def test_scoring_counts_a_parcel_on_the_promised_calendar_day_as_on_time():
    df = deliveries([("2018-02-01", 10, "SP>MG", 20, 1), ("2018-02-01", 11, "SP>MG", 20, 1)])
    test = P.test_orders(df)
    scored = P.score(test, pd.Series(10.0, index=test.index))
    assert list(scored["on_time"]) == [True, False] and list(scored["promised_days"]) == [10, 10]
    shop = P.score(test, own_estimate=True)
    assert list(shop["on_time"]) == [True, True] and list(shop["promised_days"]) == [20, 20]


def test_a_fractional_promise_is_rounded_up_to_whole_days():
    df = deliveries([("2018-02-01", 10, "SP>MG", 20, 1)])
    test = P.test_orders(df)
    assert P.score(test, pd.Series(9.2, index=test.index))["promised_days"].iloc[0] == 10


# ---- slow periods ---------------------------------------------------------------------------------------------------------


def weekly_orders(medians, per_week=250, start="2018-01-01"):
    rows = []
    for w, med in enumerate(medians):
        monday = pd.Timestamp(start) + pd.Timedelta(weeks=w)
        rows += [(str((monday + pd.Timedelta(days=i % 5)).date()), med, "SP>MG", 25, 1) for i in range(per_week)]
    return deliveries(rows)


def test_consecutive_slow_weeks_make_one_episode_with_its_size():
    typical = 10
    df = weekly_orders([typical] * 6 + [15, 16, typical, typical, 14, typical, typical])
    _, _, eps = E.find_episodes(df)
    assert [(e.weeks, e.peak_ratio) for e in eps] == [(2, 1.6), (1, 1.4)]
    assert eps[0].start == "2018-02-12" and eps[0].end == "2018-02-19" and eps[0].orders == 500


def test_a_week_below_the_threshold_is_not_slow():
    _, _, eps = E.find_episodes(weekly_orders([10] * 8 + [12.9]))
    assert eps == []


def test_a_week_with_few_orders_is_not_judged_at_all():
    df = pd.concat([weekly_orders([10] * 8), deliveries([("2018-03-05", 60, "SP>MG", 25, 1)] * 20)])
    typical, weeks, eps = E.find_episodes(df)
    assert eps == [] and typical == 10


# ---- on the real files (opt-in) -------------------------------------------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("COPILOT_REAL_DATA_TESTS") != "1" or not (olist_raw() / olist.FILES["orders"]).exists(),
    reason="set COPILOT_REAL_DATA_TESTS=1 and put the Olist files in the data folder (see DATA.md)",
)
def test_the_published_olist_numbers_still_match_the_real_files(tmp_path):
    olist.to_parquet(olist_raw(), tmp_path / "pq")
    result = olist.build_deliveries(tmp_path / "pq", tmp_path / "out")
    assert result.profile["orders_in"] == 99441 and all(c.passed for c in result.checks)
    df = pd.read_parquet(result.path)
    assert result.profile["orders"] == len(df) == 96281
    summary = {k: P.summarise(v) for k, v in P.compare(df).items()}
    assert summary["shop's own date"]["orders"] == 51822
