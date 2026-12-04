#!/usr/bin/env python3
"""Run from any working directory with the repository's backend Python environment."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATHS = [str(ROOT / p) for p in ("backend", "backend/packages/harness", "vendor/bid_audit_tools")]
sys.path[:0] = PATHS
os.environ["PYTHONPATH"] = os.pathsep.join(PATHS)

from app.experiments.collusion_audit.operator import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
