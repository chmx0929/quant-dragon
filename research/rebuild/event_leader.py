#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材结构：龙头（连板最高）/ 中军（题材内成交额最大）次日超额（2024-2026）。

题材归属用 KPL 逐日热门题材（kpl_by_code）；连板数用 limit_list_d。
输出：research/rebuild/event_leader.json
"""
from __future__ import annotations
import json, pickle, re, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
KPL = ROOT / "data/backtest/cache/kpl_by_code_20240102_20261009.pkl"
OUT = ROOT / "research/rebuild/event_leader.json"


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    kpl = pickle.loads(KPL.read_bytes())
    best = None
    for p in (ROOT / "data" / "alt").glob("limits_*.pkl"):
        m = re.fullmatch(r"limits_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    lim = pickle.loads(best[1].read_bytes())
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    picks = {"龙头": defaultdict(list), "中军": defaultdict(list), "龙头_非连板": defaultdict(list)}
    for d, rec in kpl.items():
        if d not in mkt:
            continue
        lrec = lim.get(d) or {}
        themes = defaultdict(list)
        for c, ts in rec.items():
            for t in ts:
                themes[t].append(c)
        for t, members in themes.items():
            if len(members) < 3:
                continue
            # 龙头：连板数最高（至少 2 板）
            cand = [(int((lrec.get(c) or {}).get("limit_times") or 0), c) for c in members]
            cand.sort(reverse=True)
            if cand and cand[0][0] >= 2:
                picks["龙头"][d].append(cand[0][1])
            # 中军：题材内成交额最大、且当天未涨停（可买）
            liquid = []
            for c in members:
                if c in lrec:
                    continue
                q = (mkt.get(d) or {}).get(c)
                if not q:
                    continue
                liquid.append((float(q.get("amount") or 0), c))
            if liquid:
                liquid.sort(reverse=True)
                picks["中军"][d].append(liquid[0][1])
            # 龙头_非连板：首板里连板数=1 且题材内成交额最大
            firsts = [(float(((mkt.get(d) or {}).get(c) or {}).get("amount") or 0), c)
                      for c in members if (lrec.get(c) or {}).get("limit_times") == 1]
            if firsts:
                firsts.sort(reverse=True)
                picks["龙头_非连板"][d].append(firsts[0][1])

    res = {}
    for name, byday in picks.items():
        for h in (1, 2, 3, 4):
            ex, by = [], {}
            for d, cs in byday.items():
                i = di.get(d)
                if i is None or i + 1 + h >= len(days):
                    continue
                ed, xd = days[i+1], days[i+1+h]
                if ed not in iopen or xd not in iopen:
                    continue
                ir = iopen[xd]/iopen[ed] - 1
                for c in set(cs):
                    q0 = (mkt.get(ed) or {}).get(c); q1 = (mkt.get(xd) or {}).get(c)
                    if not q0 or not q1:
                        continue
                    try:
                        e = float(q0["open"]); x = float(q1["open"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if e <= 0:
                        continue
                    v = x/e - 1 - ir
                    ex.append(v); by.setdefault(d[:4], []).append(v)
            if len(ex) < 100:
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
