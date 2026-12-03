#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""业绩快报事件：公布次日买入，按 yoy_net_profit 分组看 1-4 日超额（2024-2026）。"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/event_express.json"


def main() -> int:
    best = None
    for p in (ROOT / "data" / "alt").glob("express_*.pkl"):
        m = re.fullmatch(r"express_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    exp = pickle.loads(best[1].read_bytes())
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    groups = {"全部": lambda v: True, "高增长(>50%)": lambda v: v["yoy_net"] > 50,
              "中增长(0~50%)": lambda v: 0 < v["yoy_net"] <= 50,
              "下滑(<0)": lambda v: v["yoy_net"] < 0}
    res = {}
    for g, pred in groups.items():
        for h in (1, 2, 3, 4):
            ex, exq = [], []
            by = {}
            for d, rec in exp.items():
                i = di.get(d)
                if i is None or i + 1 + h >= len(days):
                    continue
                ed, xd = days[i+1], days[i+1+h]
                if ed not in iopen or xd not in iopen:
                    continue
                ir = iopen[xd]/iopen[ed] - 1
                for c, v in rec.items():
                    if not pred(v):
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
                    excess = x/e - 1 - ir
                    amt = float((mkt.get(d) or {}).get(c, {}).get("amount") or 0)
                    (exq if amt > 2e8 else ex).append(excess)
                    by.setdefault(d[:4], []).append(excess)
            if len(ex) + len(exq) < 200:
                continue
            a = np.array(ex + exq)
            res[f"{g}_h{h}"] = {"n": len(a), "win": round(float((a > 0).mean()*100), 1),
                                "mean": round(float(a.mean()*100), 3),
                                "t": round(float(a.mean()/(a.std(ddof=1)/np.sqrt(len(a)))), 2),
                                "by_year": {y: round(float(np.mean(v)*100), 3) for y, v in sorted(by.items())}}
        k = res.get(f"{g}_h1")
        print(f"{g}: {k if k else 'no data'}")
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
