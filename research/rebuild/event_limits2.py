#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用真实涨停池（limit_list_d）测「首板/连板 + 封单强度」的次日超额，2022-2026。

维度：limit_times（1=首板,>=2=连板）、open_times（0=未开板）、
      fd_amount/amount（封单占成交额）、first_time（早盘封板）。
输出：research/rebuild/event_limits2.json
"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/event_limits2.json"


def main() -> int:
    best = None
    for p in (ROOT / "data" / "alt").glob("limits_*.pkl"):
        m = re.fullmatch(r"limits_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    lim = pickle.loads(best[1].read_bytes())
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    conds = {
        "首板_未开板": lambda v: v["limit_times"] == 1 and v["open_times"] == 0,
        "首板_封单强": lambda v: v["limit_times"] == 1 and v["fd_ratio"] > 0.5,
        "首板_早盘封": lambda v: v["limit_times"] == 1 and v["first_time"][:4] <= "1000",
        "连板": lambda v: v["limit_times"] >= 2,
        "连板_未开板": lambda v: v["limit_times"] >= 2 and v["open_times"] == 0,
    }
    enriched = {}
    for d, rec in lim.items():
        i = di.get(d)
        if i is None:
            continue
        row = {}
        for c, v in rec.items():
            q = (mkt.get(d) or {}).get(c)
            if not q:
                continue
            amt = float(q.get("amount") or 0) * 1000.0
            v2 = dict(v)
            v2["fd_ratio"] = float(v.get("fd_amount") or 0) / amt if amt > 0 else 0.0
            row[c] = v2
        enriched[d] = row
    res = {}
    for name, pred in conds.items():
        for h in (1, 2, 3, 4):
            ex = []
            by = {}
            for d, row in enriched.items():
                i = di[d]
                if i + 1 + h >= len(days):
                    continue
                hits = [c for c, v in row.items() if pred(v)]
                if not hits:
                    continue
                ed, xd = days[i+1], days[i+1+h]
                try:
                    ir = iopen[xd]/iopen[ed] - 1
                except KeyError:
                    continue
                for c in hits:
                    q0 = (mkt.get(ed) or {}).get(c); q1 = (mkt.get(xd) or {}).get(c)
                    if not q0 or not q1:
                        continue
                    try:
                        e = float(q0["open"]); x = float(q1["open"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if e <= 0:
                        continue
                    ex.append(x/e - 1 - ir)
                    by.setdefault(d[:4], []).append(x/e - 1 - ir)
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
