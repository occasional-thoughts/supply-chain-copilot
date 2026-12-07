"""How good is the response search? Writes docs/incident-response-eval.md (and evals/results/response_eval.json).

    .venv/bin/python scripts/response_eval.py            # the full run, about 15 minutes
    .venv/bin/python scripts/response_eval.py --quick    # three ports, two durations, one exhaustive case (about 4 minutes)

Part A, a grid: every port closed for 10, 20 and 30 days. For each case: how many orders the closure makes late, and what the
engine's two ready-made fixes (air-freight the 10 worst materials, buy them elsewhere) and the search achieve. The service target is
the normal plan's on-time rate minus one point, for everyone. A method only "meets" the target if its plan really is at or above it.

Part B, greedy against exhaustive: the search is greedy, so on small cases (the 5 worst materials, each left alone, air-freighted
or bought elsewhere: 3^5 = 243 plans) every combination is planned and the true cheapest one is found. This measures how far the
search is from the best, on cases small enough to know.

Everything is computed by the planning engine on the generated network (seed 42). Costs are made-up units.
"""

import argparse
import itertools
import json
import sys
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from copilot.data import generate_dataset  # noqa: E402
from copilot.response.solver import build_frontier, build_options, evaluator, pick, refine  # noqa: E402
from copilot.scenarios import PortClosure, ScenarioStore, propose_fixes  # noqa: E402
from copilot.scenarios.fixes import response_context  # noqa: E402

MARGIN = 1.0


def disrupt(store, port, days):
    start = store.baseline.plan_start
    sc = store.create(f"{port} {days}", [PortClosure(port, start, days)], by="eval")
    return sc.id


def run_case(store, port, days, target):
    sid = disrupt(store, port, days)
    k = store.plan_of(sid).kpis()
    row = {"port": port, "days": days, "late_baseline": int(store.plan_of(None).kpis()["orders_late"]), "late_closed": int(k["orders_late"]),
           "on_time_closed": round(100 * k["on_time_rate"], 1), "target": target}
    row["added_late"] = row["late_closed"] - row["late_baseline"]
    if row["added_late"] <= 0:
        return row
    parent = store.materialize(sid)
    run = evaluator(parent)
    for fix in propose_fixes(store, sid):
        o = run(fix.changes)
        key = "air" if fix.name.lower().startswith("air") else "switch"
        row[key] = {"late": o.late_orders, "on_time": o.on_time_percent, "cost": round(o.extra_cost), "meets": o.on_time_percent >= target}
    ctx = response_context(store, sid)
    if ctx is None:
        return row
    options = build_options(ctx)
    t = time.perf_counter()
    frontier = build_frontier(parent, options)
    chosen, reached = pick(frontier, target)
    chosen = refine(frontier, chosen, {o.material: o for o in options if o.kind == "switch"}) if chosen.options else chosen
    switches = {o.material: o for o in options if o.kind == "switch"}
    for key in ("air", "switch"):
        preset = row.get(key)
        if preset is None:
            continue
        reaching = [pt for pt in frontier.points if pt.outcome.late_orders <= preset["late"]]
        if reaching:
            point = refine(frontier, min(reaching, key=lambda pt: pt.outcome.extra_cost), switches)
            preset["search_cost_to_match"] = round(point.outcome.extra_cost) if point.outcome.late_orders <= preset["late"] else None
        else:
            preset["search_cost_to_match"] = None
    row["search"] = {"late": chosen.outcome.late_orders, "on_time": chosen.outcome.on_time_percent, "cost": round(chosen.outcome.extra_cost),
                     "meets": chosen.outcome.on_time_percent >= target, "changes": len(chosen.options), "plans": frontier.evaluations,
                     "seconds": round(time.perf_counter() - t, 1)}
    return row


def exhaustive_case(store, port, days, target, n_materials=5):
    sid = disrupt(store, port, days)
    parent = store.materialize(sid)
    ctx = response_context(store, sid)
    options = [o for o in build_options(ctx) if o.material in {m for m, _ in ctx.bottlenecks[:n_materials]}]
    by_material = {}
    for o in options:
        by_material.setdefault(o.material, {})[o.kind] = o
    run = evaluator(parent)
    every = []  # (cost, late orders, on-time %, changes) for every combination
    for combo in itertools.product(*[[None, *m.values()] for m in by_material.values()]):
        chosen = [o for o in combo if o is not None]
        o = run([c.change for c in chosen])
        every.append((o.extra_cost, o.late_orders, o.on_time_percent, len(chosen)))
    frontier = build_frontier(parent, options)
    switches = {o.material: o for o in options if o.kind == "switch"}

    def search_at(goal):
        point, _ = pick(frontier, goal)
        return refine(frontier, point, switches) if point.options else point

    # 1. the search's own answer to the real target, against what every combination could do for the same service and the same money
    mine = search_at(target)
    same_service = min((c for c in every if c[1] <= mine.outcome.late_orders), key=lambda c: c[0])
    same_money = min((c for c in every if c[0] <= mine.outcome.extra_cost + 1e-9), key=lambda c: (c[1], c[0]))
    # 2. a target that the 5 materials can reach: the search against the cheapest combination that meets it
    reachable = round(max(c[2] for c in every) - 0.5, 1)
    best_meeting = min((c for c in every if c[2] >= reachable), key=lambda c: c[0])
    mine2 = search_at(reachable)
    return {
        "port": port, "days": days, "materials": len(by_material), "plans_exhaustive": len(every), "plans_search": frontier.evaluations, "target": target,
        "search": {"late": mine.outcome.late_orders, "cost": round(mine.outcome.extra_cost), "meets": mine.outcome.on_time_percent >= target},
        "same_service_cheapest": {"late": same_service[1], "cost": round(same_service[0])},
        "same_money_fewest_late": {"late": same_money[1], "cost": round(same_money[0])},
        "reachable_target": reachable,
        "reachable": {"search_cost": round(mine2.outcome.extra_cost), "search_meets": mine2.outcome.on_time_percent >= reachable, "best_cost": round(best_meeting[0])},
    }


def table(rows, header):
    return "\n".join(["| " + " | ".join(header) + " |", "|" + "---|" * len(header), *("| " + " | ".join(str(c) for c in r) + " |" for r in rows)])


def fmt(m):
    if m is None:
        return "n/a"
    return f"{m['late']} late, {m['cost']:,}{'' if m['meets'] else ' (misses target)'}"


def render(grid, exh, seconds, quick):
    helped = [r for r in grid if r.get("search")]
    lines = [
        "# How good is the response search?", "",
        "Generated by `scripts/response_eval.py" + (" --quick" if quick else "") + f"` in {seconds / 60:.1f} minutes. Network: generated, seed 42. Costs are made-up units. "
        "The target for every method is the normal plan's on-time rate minus one point. A method 'meets' it only if its re-planned result is at or above it.", "",
        "## Part A: every port closed for 10, 20 and 30 days", "",
    ]
    rows = []
    for r in grid:
        if r["added_late"] <= 0:
            rows.append([r["port"], r["days"], r["added_late"], "-", "-", "-", "closure changes nothing: no action"])
            continue
        s = r.get("search")
        if s and s["changes"] == 0 and s["meets"]:
            verdict = "the closure alone still meets the target: no action"
        elif s:
            verdict = "search meets the target" if s["meets"] else "search misses the target"
        else:
            verdict = "no search possible"
        rows.append([r["port"], r["days"], r["added_late"], fmt(r.get("air")), fmt(r.get("switch")), fmt(s), verdict])
    lines += [table(rows, ["Port", "Days", "Extra late orders", "Preset: air-freight 10", "Preset: buy elsewhere 10", "Search (stops at the target)", "Reading"]), ""]
    lines += [
        "The presets are fixed bundles of ten materials; they do not stop at the target, so they often leave fewer late orders than the target needs (and cost more). "
        "The search stops at the target. So the two columns above are not the same service level, and cost alone does not compare them. The next table does.", "",
        "### At the same service", "",
        "For each preset: how much the search needs to spend to leave no more late orders than that preset does (the cheapest point of its own frontier that gets there, then trimmed). 'Cannot' means no combination the search built gets that low.", "",
    ]
    pairs = []
    for r in grid:
        for key, label in (("air", "air-freight 10"), ("switch", "buy elsewhere 10")):
            m = r.get(key)
            if m is not None and r.get("search") and not (r["search"]["changes"] == 0 and r["search"]["meets"] and not m["meets"]):
                pairs.append((r["port"], r["days"], label, m))
    rows = []
    for port, days, label, m in pairs:
        c = m.get("search_cost_to_match")
        rel = "cannot" if c is None else (f"{round(100 * (m['cost'] - c) / m['cost'])}% less" if c < m["cost"] else ("same" if c == m["cost"] else f"{round(100 * (c - m['cost']) / m['cost'])}% more"))
        rows.append([port, days, label, f"{m['late']} late, {m['cost']:,}", "cannot get that low" if c is None else f"{c:,}", rel])
    lines += [table(rows, ["Port", "Days", "Preset", "Preset result", "Search cost for the same or fewer late orders", "Search against preset"]), ""]
    cheaper = sum(1 for _, _, _, m in pairs if m.get("search_cost_to_match") is not None and m["search_cost_to_match"] < m["cost"])
    same = sum(1 for _, _, _, m in pairs if m.get("search_cost_to_match") is not None and m["search_cost_to_match"] == m["cost"])
    dearer = sum(1 for _, _, _, m in pairs if m.get("search_cost_to_match") is not None and m["search_cost_to_match"] > m["cost"])
    cannot = sum(1 for _, _, _, m in pairs if m.get("search_cost_to_match") is None)
    lines += [f"Across {len(pairs)} preset results at the same service: the search is cheaper in {cheaper}, equal in {same}, dearer in {dearer}, and cannot reach that service in {cannot}.", ""]

    if helped:
        noop = [r for r in helped if r["search"]["changes"] == 0 and r["search"]["meets"]]
        acted = [r for r in helped if r not in noop]
        met = [r for r in acted if r["search"]["meets"]]
        secs = sorted(r["search"]["seconds"] for r in helped)
        lines += [
            f"Cases where the closure makes orders late: {len(helped)}. In {len(noop)} the closure alone still meets the target, so the answer is to do nothing. "
            f"In the other {len(acted)} the search meets the target in {len(met)} and misses it in {len(acted) - len(met)}. "
            f"Time per search: median {secs[len(secs) // 2]} s, longest {secs[-1]} s.", "",
        ]

    lines += ["## Part B: the search against trying every combination", "",
              "Each case restricts the choice to the 5 worst materials (each left alone, air-freighted or bought elsewhere), so every combination can be planned. "
              "'Same service' is the cheapest of all combinations that leave no more late orders than the search's answer; 'same money' is the fewest late orders of all "
              "combinations that cost no more than the search's answer. 'Reachable target' is a target these 5 materials can meet (the best on-time rate they reach, less 0.5 points), "
              "used because the real target is often out of reach with only 5 materials.", ""]
    rows = []
    for e in exh:
        s_, a_, m_, r_ = e["search"], e["same_service_cheapest"], e["same_money_fewest_late"], e["reachable"]
        rows.append([
            e["port"], e["days"], f"{e['plans_exhaustive']} / {e['plans_search']}", f"{s_['late']} late, {s_['cost']:,}",
            f"{a_['cost']:,}" + (" (" + f"{round(100 * (s_['cost'] - a_['cost']) / a_['cost'])}% less)" if a_["cost"] < s_["cost"] and a_["cost"] else ""),
            f"{m_['late']} late" + (f" ({s_['late'] - m_['late']} fewer)" if m_["late"] < s_["late"] else ""),
            f"{e['reachable_target']}%: search {'meets it' if r_['search_meets'] else 'misses it'} at {r_['search_cost']:,}; best {r_['best_cost']:,}",
        ])
    lines += [table(rows, ["Port", "Days", "Plans (all / search)", "Search", "Cheapest of all at same service", "Fewest late of all at same money", "Reachable target"]), ""]
    lines += [
        "## What this does and does not show", "",
        "- The search is compared with the engine's own presets and, on small cases, with the true best. It is not compared with a commercial optimiser.",
        "- Part B uses only 5 materials, so it shows the gap on small cases; on the full set of up to 14 materials the true best is unknown.",
        "- Fixes interact (an order may need two late materials fixed before it is rescued). The search starts from options that help alone, so it can miss pairs that only help together. Part B counts such misses only when they fall among those 5 materials.",
        "- The two cases the search cannot match (Shanghai 30 days) are ones where a preset leaves fewer late orders than the normal plan has (39 against 40): the presets also fix lateness that existed before the closure. The search only considers materials the closure made later, by design, since the incident is about the closure.",
        "- The network, lead times, air-freight time (5 days) and premiums are assumptions in the generator; costs are in made-up units.",
        "- One generated network, one plan start. The results say how the method behaves, not what any real company would see.", "",
    ]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    started = time.perf_counter()
    store = ScenarioStore(generate_dataset(seed=42))
    base = store.plan_of(None).kpis()
    target = round(100 * base["on_time_rate"] - MARGIN, 1)
    ports = sorted({s.port for s in store.baseline.suppliers.values()})
    durations = (20, 30) if args.quick else (10, 20, 30)
    if args.quick:
        ports = [p for p in ports if p in ("Chennai", "Shanghai", "Rotterdam")]
    grid = []
    for port in ports:
        for days in durations:
            grid.append(run_case(store, port, days, target))
            print(port, days, grid[-1].get("search"), flush=True)
    cases = [("Chennai", 20)] if args.quick else [("Chennai", 20), ("Chennai", 30), ("Mumbai", 30)]
    exh = []
    for port, days in cases:
        r = next((g for g in grid if g["port"] == port and g["days"] == days), None)
        if r is not None and r["added_late"] <= 0:
            continue
        exh.append(exhaustive_case(store, port, days, target))
        print("exhaustive", exh[-1], flush=True)
    seconds = time.perf_counter() - started
    (ROOT / "evals" / "results").mkdir(parents=True, exist_ok=True)
    (ROOT / "evals" / "results" / "response_eval.json").write_text(json.dumps({"grid": grid, "exhaustive": exh, "target": target, "seconds": seconds}, indent=1, default=str))
    text = render(grid, exh, seconds, args.quick)
    out = ROOT / "docs" / ("incident-response-eval-quick.md" if args.quick else "incident-response-eval.md")
    out.write_text(text)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
