from __future__ import annotations

import logging
import sys


def setup_logging(level: str = "INFO") -> None:
    """Plain, greppable log lines: time level logger message."""
    root = logging.getLogger()
    if getattr(root, "_sv_configured", False):
        root.setLevel(level.upper())
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    root.addHandler(handler)
    root.setLevel(level.upper())
    root._sv_configured = True  # type: ignore[attr-defined]
    logging.getLogger("uvicorn.access").setLevel("WARNING")
