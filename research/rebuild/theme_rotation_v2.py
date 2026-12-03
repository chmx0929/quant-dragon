#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材/板块轮动 v2：用真实涨停池构造行业热度，买「最热行业内非涨停的最强股」。

规则（T 日收盘）：
  · 行业热度 = 当日该行业涨停家数（limit_list_d），要求 >= 2
  · 取最热行业；在该行业内选「成交额/20日均额」最大且当日未涨停、A>5e7、C>2 的 1 只
  · T+1 开盘买，持 4 日开盘卖，成本 0.26%；每日 1 只、最多 3 仓
输出：research/rebuild/theme_rotation_v2.json
"""
from __future__ import annotations
import argparse, json, pickle, re, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
IND = ROOT / "research/selection_lab/industry_map.pkl"
OUT = ROOT / "research/rebuild/theme_rotation_v2.json"
COST = 0.0026
SLOTS = 3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20220104")
    ap.add_argument("--end", default="20261127")
    ap.add_argument("--hold", type=int, default=4)
    ap.add_argument("--min-heat", type=int, default=2)
    a = ap.parse_args()
    best = None
    for p in (ROOT / "data" / "alt").glob("limits_*.pkl"):
        m = re.fullmatch(r"limits_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    lim = pickle.loads(best[1].read_bytes())
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    ind = pickle.loads(IND.read_bytes())
    days = [d for d in sorted(mkt) if a.start <= d <= a.end]
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    trades = []; active = []
    for i in range(25, len(days) - a.hold - 1):
        d = days[i]
        active = [t for t in active if t["exit_i"] > i]
        if len(active) >= SLOTS:
            continue
        rec = lim.get(d) or {}
        if not rec:
            continue
        heat = defaultdict(int)
        for c in rec:
            s = ind.get(c)
            if s:
                heat[s] += 1
        if not heat:
            continue
        top_ind, top_n = max(heat.items(), key=lambda x: x[1])
        if top_n < a.min_heat:
            continue
        cands = []
        for c, q in (mkt.get(d) or {}).items():
            if ind.get(c) != top_ind or c in rec:
                continue
            amt = float(q.get("amount") or 0) * 1000.0
            if amt < 5e7 or float(q.get("close") or 0) < 2:
                continue
            hist = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("amount") or 0) * 1000.0
                    for k in range(max(0, i-20), i)]
            if not hist:
                continue
            ratio = amt / max(np.mean(hist), 1e-9)
            cands.append((ratio, c))
        if not cands:
            continue
        cands.sort(reverse=True)
        c = cands[0][1]
        ed, xd = days[i+1], days[i+1+a.hold]
        q0 = (mkt.get(ed) or {}).get(c); q1 = (mkt.get(xd) or {}).get(c)
        if not q0 or not q1:
            continue
        try:
            e = float(q0["open"]); x = float(q1["open"]); ir = iopen[xd]/iopen[ed] - 1
        except (KeyError, TypeError, ValueError):
            continue
        if e <= 0 or e >= float((mkt.get(d) or {}).get(c, {}).get("close") or 0) * 1.095:
            continue
        net = x/e - 1 - COST
        trades.append({"date": d, "code": c, "net": net, "ex_sse": net - ir})
        active.append({"code": c, "exit_i": i + 1 + a.hold})
    if not trades:
        print("no trades"); return 2
    by = defaultdict(list)
    for t in trades:
        by[t["date"][:4]].append(t)
    yearly = {}
    for y, ts in sorted(by.items()):
        eq = 1.0
        for t in ts:
            eq *= (1 + t["net"]/SLOTS)
        yearly[y] = {"n": len(ts), "cum": round((eq-1)*100, 2),
                     "ex_sse": round(float(np.mean([t["ex_sse"] for t in ts]))*100, 3),
                     "win": round(float(np.mean([t["ex_sse"] > 0 for t in ts])*100), 1)}
    allv = np.array([t["ex_sse"] for t in trades])
    res = {"start": a.start, "end": a.end, "hold": a.hold, "min_heat": a.min_heat,
           "n": len(trades), "ex_mean": round(float(allv.mean()*100), 3),
           "t": round(float(allv.mean()/(allv.std(ddof=1)/np.sqrt(len(allv)))), 2),
           "win": round(float((allv > 0).mean()*100), 1), "by_year": yearly}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
