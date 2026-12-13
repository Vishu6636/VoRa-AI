"""Repo-root wrapper delegating `python scripts/loadtest.py` to `apps/api/scripts/loadtest.py`."""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

target = Path(__file__).resolve().parents[1] / "apps" / "api" / "scripts" / "loadtest.py"
sys.argv[0] = str(target)
runpy.run_path(str(target), run_name="__main__")
