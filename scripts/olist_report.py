"""Write docs/olist-delivery-analysis.md from the cleaned Olist table (run scripts/olist_build.py first).

    .venv/bin/python scripts/olist_report.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from copilot.realdata.delivery_report import render  # noqa: E402
from copilot.realdata.paths import olist_parquet  # noqa: E402

if __name__ == "__main__":
    df = pd.read_parquet(olist_parquet() / "deliveries.parquet")
    text = render(df)
    (ROOT / "docs" / "olist-delivery-analysis.md").write_text(text)
    print(text)
