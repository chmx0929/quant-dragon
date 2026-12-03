#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对照组：百亿市值股票池的「随机选一只」与「全池平均」超额，用来判断
人工规则的负超额是规则本身还是市值池整体跑输指数。
"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np
ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/manual_rules_control.json"
COST = 0.0026


def load_basic():
    best = None
    for p in (ROOT / "data" / "alt").glob("basic_*.pkl"):
        m = re.fullmatch(r"basic_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    return pickle.loads(best[1].read_bytes()) if best else {}


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    basic = load_basic()
    days = sorted(mkt)
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    rng = np.random.default_rng(7)
    res = {}
    for h in (1, 3, 5):
        all_ex, rand_ex = [], []
        for i in range(30, len(days)-h-2):
            d = days[i]
            bd = basic.get(d) or {}
            pool = [c for c, v in (mkt.get(d) or {}).items()
                    if (bd.get(c) or {}).get("total_mv") and float(bd[c]["total_mv"]) * 1e4 >= 1e10]
            if not pool:
                continue
            ed, xd = days[i+1], days[i+1+h]
            io = iopen.get(xd), iopen.get(ed)
            if not io[0] or not io[1]:
                continue
            ir = io[0]/io[1] - 1
            vals = []
            for c in pool:
                q0 = (mkt.get(ed) or {}).get(c); q1 = (mkt.get(xd) or {}).get(c)
                if not q0 or not q1:
                    continue
                try:
                    r = float(q1["open"])/float(q0["open"]) - 1 - COST
                except (KeyError, TypeError, ValueError, ZeroDivisionError):
                    continue
                vals.append(r - ir)
            if not vals:
                continue
            all_ex.append(float(np.mean(vals)))
            rand_ex.append(float(vals[int(rng.integers(0, len(vals)))]))
        for nm, arr in (("pool_mean", all_ex), ("random1", rand_ex)):
            a = np.array(arr)
            res.setdefault(f"hold{h}", {})[nm] = {
                "n": len(a), "ex_win": round(float((a > 0).mean()*100), 1),
                "ex_mean": round(float(a.mean()*100), 3)}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
