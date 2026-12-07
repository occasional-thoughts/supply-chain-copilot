"""Generate the synthetic dataset, run the plan, and print a summary.

Run from the project folder:
    .venv/bin/python scripts/run_baseline.py
"""

from copilot.data import generate_dataset
from copilot.planning import plan


def main() -> None:
    ds = generate_dataset(seed=42)
    result = plan(ds)

    print(f"Items: {len(ds.items)}  BOM lines: {len(ds.bom)}  Customer orders: {len(ds.customer_orders)}")
    print(f"Plan start: {ds.plan_start}")
    print()
    for name, value in result.kpis().items():
        print(f"{name:28s} {value:.3f}" if isinstance(value, float) else f"{name:28s} {value}")

    late = result.late_orders()
    if late:
        print("\nFirst late orders and their root cause chain:")
        for r in late[:5]:
            chain = " <- ".join(r.cause_chain)
            print(f"  {r.order.id} {r.order.item_id} due {r.order.due_date} "
                  f"late {r.late_days}d  [{chain}]")


if __name__ == "__main__":
    main()
