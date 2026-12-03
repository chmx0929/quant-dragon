#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Audit stk_factor_pro panel NaNs: pre-list vs suspension vs actionable gaps."""
from __future__ import annotations

import json
import pickle
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "artifacts" / "stk_factor_nan_audit.json"


def main() -> int:
    panel = pickle.loads((CACHE / "stk_factor_panel.pkl").read_bytes())
    dates = [str(x) for x in panel["dates"]]
    codes = [str(x) for x in panel["codes"]]
    mat = panel["mat"]
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    n_d, n_c, n_f = mat.shape
    nan = np.isnan(mat)
    total = mat.size; total_nan = int(nan.sum())
    pre = post = 0; no_data = 0; actionable_cells = 0; mkt_absent = 0
    per_code = {}
    for j, c in enumerate(codes):
        col = mat[:, j, :]
        all_nan = np.all(nan[:, j, :], axis=1)
        any_finite = np.any(np.isfinite(col), axis=1)
        first = int(np.argmax(any_finite)) if any_finite.any() else -1
        if first < 0:
            no_data += 1
            per_code[c] = {"first": -1, "nan_cells": int(nan[:, j, :].sum())}
            continue
        # pre-list NaN: before first finite (structural if list later)
        pre += int(nan[:first, j, :].sum())
        post += int(nan[first:, j, :].sum())
        act = 0; absent = 0
        for k, d in enumerate(dates):
            if not all_nan[k]:
                continue
            if d in mkt and c in mkt[d]:
                act += 1
            else:
                absent += 1
        actionable_cells += act; mkt_absent += absent
        per_code[c] = {"first": first, "post_nan_rows": int(nan[first:, j, :].any(axis=1).sum()),
                       "actionable_rows": act, "mkt_absent_rows": absent,
                       "list": (meta.get(c) or {}).get("list"), "delist": (meta.get(c) or {}).get("delist")}
    out = {"shape": list(mat.shape), "total_cells": total, "nan_cells": total_nan,
           "nan_pct": round(100*total_nan/total, 3),
           "pre_first_nan_cells": pre, "post_first_nan_cells": post,
           "no_data_codes": no_data, "actionable_rows": actionable_cells,
           "marketx_absent_rows": mkt_absent,
           "top_actionable": sorted(((v.get("actionable_rows", 0), c) for c, v in per_code.items()), reverse=True)[:20],
           "note": "pre_first = before first finite value; actionable = marketx row exists but factor all-NaN; absent = no marketx row (suspension/pre-list)."}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1)[:5000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
