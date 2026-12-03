#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""「中军」策略：题材内成交额最大、且当日未涨停的那只，次日开盘买，持 h 日。

用户框架：先看板块，再在板块里找中军（不是龙头——龙头往往是连板，买不进/追高）。
回测：1 只/天、最多 3 仓、含成本 0.26%、剔除开盘涨停。
输出：research/rebuild/strategy_zhongjun.json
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
OUT = ROOT / "research/rebuild/strategy_zhongjun.json"
COST = 0.0026
SLOTS = 3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hold", type=int, default=1)
    ap.add_argument("--start", default="20240102")
    ap.add_argument("--end", default="20261009")
    ap.add_argument("--rule", default="heat", choices=("heat", "ret5neg"))
    a = ap.parse_args()
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    kpl = pickle.loads(KPL.read_bytes())
    best = None
    for p in (ROOT / "data" / "alt").glob("limits_*.pkl"):
        m = re.fullmatch(r"limits_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    lim = pickle.loads(best[1].read_bytes())
    days = [d for d in sorted(mkt) if a.start <= d <= a.end]
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    trades = []
    active = []
    for i in range(25, len(days) - a.hold - 1):
        d = days[i]
        active = [t for t in active if t["enter_i"] + a.hold > i]
        if len(active) >= SLOTS:
            continue
        rec = kpl.get(d)
        if not rec:
            continue
        lrec = lim.get(d) or {}
        themes = defaultdict(list)
        for c, ts in rec.items():
            for t in ts:
                themes[t].append(c)
        best_c, best_score = None, ((-1e9, -1) if a.rule == "ret5neg" else (-1, -1.0))
        for t, members in themes.items():
            if len(members) < 3:
                continue
            heat = sum(1 for c in members if c in lrec)
            cands = []
            for c in members:
                if c in lrec:
                    continue
                q = (mkt.get(d) or {}).get(c)
                if not q:
                    continue
                amt = float(q.get("amount") or 0) * 1000.0
                if amt < 2e8:
                    continue
                hist = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("amount") or 0) * 1000.0
                        for k in range(max(0, i-20), i)]
                ratio = amt / max(np.mean(hist), 1e-9) if hist else 1.0
                cands.append((amt, ratio, c, heat))
            if not cands:
                continue
            cands.sort(reverse=True)
            for (amt2, ratio2, c, heat2) in cands[:3]:
                c5 = float(((mkt.get(d) or {}).get(c) or {}).get("close") or 0)
                p5 = float(((mkt.get(days[i-5]) or {}).get(c) or {}).get("close") or 0) if i >= 5 else 0
                ret5 = (c5/p5 - 1) if p5 > 0 else 0.0
                if a.rule == "ret5neg":
                    if ret5 >= 0:
                        continue
                    score = (ret5, heat2)      # 跌得最多优先
                    if best_score == (-1e9, -1) or score < best_score:
                        best_score, best_c = score, c
                else:
                    score = (heat2, amt2)
                    if score > best_score:
                        best_score, best_c = score, c
        if best_c is None:
            continue
        ed, xd = days[i+1], days[i+1+a.hold]
        q0 = (mkt.get(ed) or {}).get(best_c); q1 = (mkt.get(xd) or {}).get(best_c)
        if not q0 or not q1:
            continue
        try:
            e = float(q0["open"]); x = float(q1["open"]); ir = iopen[xd]/iopen[ed] - 1
        except (KeyError, TypeError, ValueError):
            continue
        if e <= 0 or e >= float((mkt.get(d) or {}).get(best_c, {}).get("close") or 0) * 1.095:
            continue
        net = x/e - 1 - COST
        trades.append({"date": d, "code": best_c, "net": net, "ex": net - ir})
        active.append({"code": best_c, "enter_i": i + 1})
    if not trades:
        print("no trades"); return 2
    by = {}
    for t in trades:
        by.setdefault(t["date"][:4], []).append(t)
    yearly = {}
    for y, ts in sorted(by.items()):
        eq = 1.0
        for t in ts:
            eq *= (1 + t["net"]/SLOTS)
        yearly[y] = {"n": len(ts), "cum": round((eq-1)*100, 2),
                     "ex": round(float(np.mean([t["ex"] for t in ts]))*100, 3),
                     "win": round(float(np.mean([t["ex"] > 0 for t in ts])*100), 1)}
    allv = np.array([t["ex"] for t in trades])
    res = {"hold": a.hold, "n": len(trades), "ex_mean": round(float(allv.mean())*100, 3),
           "t": round(float(allv.mean()/(allv.std(ddof=1)/np.sqrt(len(allv)))), 2),
           "win": round(float((allv > 0).mean()*100), 1), "by_year": yearly}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
