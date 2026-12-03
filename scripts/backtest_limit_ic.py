#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compute rank IC / TopK spread for the limit-board proxy without a full rerun."""
from __future__ import annotations

import json
import pickle
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scipy.stats import spearmanr  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "data" / "plugin" / "quantbox_limit_ic.json"
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def main() -> int:
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(d for d in mkt if d >= "20240102")
    idx = pickle.loads(next(CACHE.glob("index_000001SH_*.pkl")).read_bytes())
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    ics, spreads = [], []
    for i, day in enumerate(days):
        if i < 21 or i + 4 >= len(days) or day not in idx or days[i+3] not in idx:
            continue
        cand = []
        for code, q in mkt[day].items():
            if not code.split(".")[0].startswith(MAIN):
                continue
            name = str((meta.get(code) or {}).get("name") or "")
            if "ST" in name.upper():
                continue
            pct = num(q.get("pct_chg")); amount = num(q.get("amount")) / 1e5
            if pct < 9.8 or amount < 1:
                continue
            score = min(pct / 10, 1) * 50 + min(amount / 10, 1) * 50
            cand.append((score, code))
        if len(cand) < 10:
            continue
        ex = []
        for score, code in cand:
            q0 = mkt[day].get(code); q3 = mkt[days[i+3]].get(code)
            if not q0 or not q3 or not num(q0.get("close")):
                continue
            fwd = num(q3.get("close")) / num(q0.get("close")) - 1
            ex.append((score, fwd - (idx[days[i+3]] / idx[day] - 1)))
        if len(ex) < 10:
            continue
        rho = spearmanr([x[0] for x in ex], [x[1] for x in ex]).correlation
        if rho == rho:
            ics.append(float(rho))
        ex.sort(key=lambda x: -x[0])
        k = min(5, len(ex) // 2)
        spreads.append(statistics.fmean(x[1] for x in ex[:k]) - statistics.fmean(x[1] for x in ex[-k:]))
    out = {"top1_ic": round(statistics.fmean(ics), 4) if ics else None,
           "top_minus_bottom_pct": round(statistics.fmean(spreads) * 100, 3) if spreads else None,
           "ic_days": len(ics), "proxy_note": "pct>=9.8 + amount score; not limit_list_d board count"}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
