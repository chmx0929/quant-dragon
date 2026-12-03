#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Refresh every QuantBox snapshot (rank/concepts/indices/schemes/health)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
STEPS = ["export_quantbox_rank.py", "export_quantbox_concepts.py",
         "build_stock_taxonomy.py",
         "export_quantbox_indices.py", "export_quantbox_schemes.py",
         "export_quantbox_regime.py", "export_quantbox_portfolio.py",
         "export_quantbox_health.py"]


def main() -> int:
    for name in STEPS:
        print(f"[all] {name}", flush=True)
        r = subprocess.run([PY, str(ROOT / "scripts" / name)], cwd=ROOT)
        if r.returncode != 0:
            print(f"[all] {name} failed: {r.returncode}", file=sys.stderr)
            return r.returncode
    print("[all] done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
