"""Start a service the way a container does: JSON logs, no per-request access log (our middleware writes it), proper shutdown.

    python -m copilot.serve api      # the Copilot API on port 8000
    python -m copilot.serve erp      # the mock ERP on port 8100

Environment: HOST (default 0.0.0.0 inside a container; bind to 127.0.0.1 when running on a laptop), PORT, LOG_LEVEL.
"""

from __future__ import annotations

import os
import sys

import uvicorn

from copilot.observability import configure_logging

SERVICES = {"api": ("copilot.api.app:app", "copilot-api", 8000), "erp": ("mock_erp.app:app", "mock-erp", 8100)}


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in SERVICES:
        print(__doc__)
        return 2
    target, name, default_port = SERVICES[argv[0]]
    level = os.environ.get("LOG_LEVEL", "INFO")
    configure_logging(name, level)
    uvicorn.run(
        target,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", default_port)),
        log_config=None,  # leave logging to us: uvicorn's own lines then come out as JSON too
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
