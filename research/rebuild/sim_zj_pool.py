#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""中军池「全买」组合：每天把所有符合条件的中军等权买入，持 h 日，含成本。

用来回答：这个 alpha 需要多少分散才能兑现？
输出：research/rebuild/sim_zj_pool.json
"""
from __future__ import annotations
import argparse, json, pickle, re, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
KPL = ROOT / "data/backtest/cache/kpl_by_code_20240102_20261009.pkl"
OUT = ROOT / "research/rebuild/sim_zj_pool.json"
COST = 0.0026


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hold", type=int, default=3)
    ap.add_argument("--min-amt", type=float, default=5e7)
    a = ap.parse_args()
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    kpl = pickle.loads(KPL.read_bytes())
    best = None
    for p in (ROOT / "data" / "alt").glob("limits_*.pkl"):
        m = re.fullmatch(r"limits_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    lim = pickle.loads(best[1].read_bytes())
    days = [d for d in sorted(mkt) if "20240102" <= d <= "20261009"]
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    ret1 = {}
    import collections
    daily = collections.defaultdict(list)
    for i in range(25, len(days) - a.hold - 1):
        d = days[i]
        rec = kpl.get(d)
        if not rec:
            continue
        lrec = lim.get(d) or {}
        themes = defaultdict(list)
        for c, ts in rec.items():
            for t in ts:
                themes[t].append(c)
        for t, members in themes.items():
            heat = sum(1 for c in members if c in lrec)
            if heat < 2:
                continue
            pool = []
            for c in members:
                if c in lrec:
                    continue
                q = (mkt.get(d) or {}).get(c)
                if not q:
                    continue
                amt = float(q.get("amount") or 0) * 1000.0
                if amt < a.min_amt:
                    continue
                pool.append((amt, c))
            pool.sort(reverse=True)
            for amt, c in pool[:3]:
                closes = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("close") or np.nan)
                          for k in range(i-5, i+1)]
                if len(closes) < 6 or not np.isfinite(closes).all():
                    continue
                if closes[-1]/closes[0] - 1 >= 0:
                    continue
                ed, xd = days[i+1], days[i+1+a.hold]
                q0 = (mkt.get(ed) or {}).get(c); q1 = (mkt.get(xd) or {}).get(c)
                if not q0 or not q1:
                    continue
                try:
                    e = float(q0["open"]); x = float(q1["open"]); ir = iopen[xd]/iopen[ed] - 1
                except (KeyError, TypeError, ValueError):
                    continue
                if e <= 0:
                    continue
                daily[ed].append((x/e - 1 - COST, ir))
    if not daily:
        print("no trades"); return 2
    by = {}
    for d, lst in daily.items():
        r = float(np.mean([x[0] for x in lst]))
        ir = float(np.mean([x[1] for x in lst]))
        by.setdefault(d[:4], []).append((r, ir, len(lst)))
    yearly = {}
    for y, lst in sorted(by.items()):
        eq = 1.0
        for r, ir, n in lst:
            eq *= (1 + r)
        yearly[y] = {"n_days": len(lst), "avg_pos": round(float(np.mean([n for _, _, n in lst])), 1),
                     "cum": round((eq-1)*100, 2)}
    allr = [r for lst in by.values() for r, _, _ in lst]
    res = {"hold": a.hold, "n_days": len(allr), "daily_mean": round(float(np.mean(allr))*100, 3),
           "by_year": yearly}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
