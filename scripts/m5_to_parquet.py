"""Convert the downloaded M5 CSV files to Parquet (outside the repository). Usage: .venv/bin/python scripts/m5_to_parquet.py"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from copilot.realdata.m5 import to_parquet  # noqa: E402
from copilot.realdata.paths import m5_parquet, m5_raw  # noqa: E402

if __name__ == "__main__":
    started = time.time()
    counts = to_parquet(m5_raw(), m5_parquet())
    for name, n in counts.items():
        print(f"{name:<12} {n:>12,} rows")
    print(f"written to {m5_parquet()} in {time.time() - started:.0f}s")
