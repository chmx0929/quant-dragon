#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙虎榜席位：机构/营业部净买强度 → 次日 1-4 日超额（2024-2026）。"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/event_topinst.json"


def main() -> int:
    best = None
    for p in (ROOT / "data" / "alt").glob("top_inst_*.pkl"):
        m = re.fullmatch(r"top_inst_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    ti = pickle.loads(best[1].read_bytes())
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    conds = {
        "净买占比>0.3": lambda r: r["ratio"] > 0.3,
        "净买占比>0.6": lambda r: r["ratio"] > 0.6,
        "净卖出(<-0.3)": lambda r: r["ratio"] < -0.3,
        "全部": lambda r: True,
    }
    res = {}
    for name, pred in conds.items():
        for h in (1, 3):
            ex, by = [], {}
            for d, rec in ti.items():
                i = di.get(d)
                if i is None or i + 1 + h >= len(days):
                    continue
                ed, xd = days[i+1], days[i+1+h]
                if ed not in iopen or xd not in iopen:
                    continue
                ir = iopen[xd]/iopen[ed] - 1
                for c, v in rec.items():
                    net = float(v.get("net") or 0)
                    gross = float(v.get("gross") or 0)
                    if gross <= 0:
                        continue
                    r = {"ratio": net/gross}
                    if not pred(r):
                        continue
                    q0 = (mkt.get(ed) or {}).get(c); q1 = (mkt.get(xd) or {}).get(c)
                    if not q0 or not q1:
                        continue
                    try:
                        e = float(q0["open"]); x = float(q1["open"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if e <= 0:
                        continue
                    v2 = x/e - 1 - ir
                    ex.append(v2); by.setdefault(d[:4], []).append(v2)
            if len(ex) < 200:
                continue
            a = np.array(ex)
            res[f"{name}_h{h}"] = {"n": len(a), "win": round(float((a > 0).mean()*100), 1),
                                   "mean": round(float(a.mean()*100), 3),
                                   "t": round(float(a.mean()/(a.std(ddof=1)/np.sqrt(len(a)))), 2),
                                   "by_year": {y: round(float(np.mean(v)*100), 3) for y, v in sorted(by.items())}}
        k = res.get(f"{name}_h1")
        print(f"{name}: {k if k else 'no data'}")
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
