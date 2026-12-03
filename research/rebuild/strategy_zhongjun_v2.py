#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""中军策略 v2（干净实现）：题材热度>=2 的中军池中，选「5 日跌」的一只。

规则：
  · T 日收盘，题材内涨停数 >= 2（有热度）
  · 中军 = 题材内成交额前 3、且当日未涨停、成交额 > 2 亿
  · 仅取 5 日跌幅 < 0 的；按题材热度降序、跌幅升序选第 1
  · T+1 开盘买，持 hold 日开盘卖；最多 3 仓、每天最多 1 笔；成本 0.26%
输出：research/rebuild/strategy_zhongjun_v2.json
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
OUT = ROOT / "research/rebuild/strategy_zhongjun_v2.json"
COST = 0.0026
SLOTS = 3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hold", type=int, default=3)
    ap.add_argument("--start", default="20240102")
    ap.add_argument("--end", default="20261009")
    ap.add_argument("--min-amt", type=float, default=2e8)
    ap.add_argument("--pick", default="heat", choices=("heat", "drop", "amt"))
    ap.add_argument("--slots", type=int, default=3)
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
    open_exits = []          # 已建仓未到期的出场日索引
    for i in range(25, len(days) - a.hold - 1):
        open_exits = [x for x in open_exits if x > i + 1]
        if len(open_exits) >= a.slots:
            continue
        d = days[i]
        rec = kpl.get(d)
        if not rec:
            continue
        lrec = lim.get(d) or {}
        themes = defaultdict(list)
        for c, ts in rec.items():
            for t in ts:
                themes[t].append(c)
        cands = []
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
            if not pool:
                continue
            pool.sort(reverse=True)
            for amt, c in pool[:3]:
                closes = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("close") or np.nan)
                          for k in range(i - 5, i + 1)]
                if len(closes) < 6 or not np.isfinite(closes).all():
                    continue
                ret5 = closes[-1] / closes[0] - 1
                if ret5 >= 0:
                    continue
                cands.append({"code": c, "heat": heat, "ret5": ret5, "amt": amt})
        if not cands:
            continue
        if a.pick == "heat":
            cands.sort(key=lambda x: (-x["heat"], x["ret5"]))
        elif a.pick == "drop":
            cands.sort(key=lambda x: (x["ret5"], -x["heat"]))
        else:
            cands.sort(key=lambda x: (-x["amt"],))
        pick = cands[0]
        c = pick["code"]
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
        trades.append({"date": d, "code": c, "net": net, "ex": net - ir})
        open_exits.append(i + 1 + a.hold)

    if not trades:
        print("no trades"); return 2
    by = {}
    for t in trades:
        by.setdefault(t["date"][:4], []).append(t)
    yearly = {}
    for y, ts in sorted(by.items()):
        eq = 1.0
        for t in ts:
            eq *= (1 + t["net"]/a.slots)
        yearly[y] = {"n": len(ts), "cum": round((eq-1)*100, 2),
                     "ex": round(float(np.mean([t["ex"] for t in ts]))*100, 3),
                     "win": round(float(np.mean([t["ex"] > 0 for t in ts])*100), 1)}
    allv = np.array([t["ex"] for t in trades])
    res = {"hold": a.hold, "pick": a.pick, "slots": a.slots, "n": len(trades),
           "ex_mean": round(float(allv.mean())*100, 3),
           "t": round(float(allv.mean()/(allv.std(ddof=1)/np.sqrt(len(allv)))), 2),
           "win": round(float((allv > 0).mean()*100), 1), "by_year": yearly}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
