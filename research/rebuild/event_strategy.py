#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按用户约束测事件策略：1 只/天、≤3 仓、持 4 天、含成本。

事件源：公告关键词（增持 / 回购 / 业绩预增严格版 / 立案处罚）。
每日若有多个候选，按「当日成交额/20日均额」取最大的一只（关注度最高）。
输出：research/rebuild/event_strategy.json
"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/event_strategy.json"
COST = 0.0026      # 单笔往返
SLOTS = 3          # 最多 3 仓
HOLD = 4

NEG = ("预减", "预亏", "首亏", "续亏", "减持", "解除")
CATS = {
    "增持": lambda t: ("增持" in t) and not any(n in t for n in NEG),
    "回购": lambda t: ("回购" in t) and not any(n in t for n in NEG),
    "业绩预增严格": lambda t: any(k in t for k in ("预增", "略增", "扭亏")) and not any(n in t for n in NEG),
}


def main() -> int:
    best = None
    for p in (ROOT / "data" / "alt").glob("anns_*.pkl"):
        m = re.fullmatch(r"anns_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    anns = pickle.loads(best[1].read_bytes())
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    iclose = {str(r["trade_date"]): float(r["close"]) for _, r in idx.iterrows()}

    res = {}
    for cat, pred in CATS.items():
        daily = {}
        for d, rec in anns.items():
            hits = [c for c, titles in rec.items() if any(pred(t) for t in titles)]
            if hits:
                daily[d] = hits
        trades = []
        active = []
        for d in sorted(daily):
            i = di.get(d)
            if i is None or i + 1 + HOLD >= len(days):
                continue
            active = [t for t in active if t["exit_i"] > i + 1]
            if len(active) >= SLOTS:
                continue
            # 按成交额/20 日均额排序
            best_c, best_r = None, -1
            for c in daily[d]:
                q = (mkt.get(d) or {}).get(c)
                if not q:
                    continue
                amt = float(q.get("amount") or 0)
                hist = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("amount") or 0) for k in range(max(0, i-20), i)]
                if not hist:
                    continue
                ratio = amt / max(np.mean(hist), 1e-9)
                if ratio > best_r:
                    best_r, best_c = ratio, c
            if best_c is None:
                continue
            ed, xd = days[i+1], days[i+1+HOLD]
            q0 = (mkt.get(ed) or {}).get(best_c); q1 = (mkt.get(xd) or {}).get(best_c)
            if not q0 or not q1:
                continue
            try:
                e = float(q0["open"]); x = float(q1["open"])
                ir = iopen[xd]/iopen[ed] - 1
            except (KeyError, TypeError, ValueError):
                continue
            if e <= 0:
                continue
            r = x/e - 1 - COST
            trades.append({"date": d, "code": best_c, "net": r, "ex": r - ir})
            active.append({"code": best_c, "exit_i": i + 1 + HOLD})
        if not trades:
            continue
        by = {}
        for t in trades:
            by.setdefault(t["date"][:4], []).append(t)
        # 组合口径：每笔 1/3 仓
        year_stats = {}
        for y, ts in sorted(by.items()):
            eq = 1.0
            for t in ts:
                eq *= (1 + t["net"] / SLOTS)
            ex_eq = 1.0
            for t in ts:
                ex_eq *= (1 + t["ex"] / SLOTS)
            year_stats[y] = {"n": len(ts), "cum": round((eq-1)*100, 2),
                             "ex_cum": round((ex_eq-1)*100, 2),
                             "win": round(float(np.mean([t["ex"] > 0 for t in ts])*100), 1)}
        allv = np.array([t["ex"] for t in trades])
        res[cat] = {"n": len(trades), "win": round(float((allv > 0).mean()*100), 1),
                    "ex_mean": round(float(allv.mean()*100), 3),
                    "t": round(float(allv.mean()/(allv.std(ddof=1)/np.sqrt(len(allv)))), 2),
                    "by_year": year_stats}
        print(cat, json.dumps(res[cat], ensure_ascii=False))
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
