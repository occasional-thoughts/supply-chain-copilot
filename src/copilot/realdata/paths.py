"""Where the real data lives: a folder OUTSIDE the repository (the licences do not allow redistributing it)."""

from __future__ import annotations

import os
from pathlib import Path


def data_dir() -> Path:
    """The data folder. Override with COPILOT_DATA_DIR."""
    return Path(os.environ.get("COPILOT_DATA_DIR", Path.home() / "Downloads" / "supply-chain-copilot-data"))


def m5_raw() -> Path:
    return data_dir() / "m5-raw"


def m5_parquet() -> Path:
    return data_dir() / "m5-parquet"


def olist_raw() -> Path:
    return data_dir() / "olist-raw"


def olist_parquet() -> Path:
    return data_dir() / "olist-parquet"
