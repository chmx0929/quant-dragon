#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公告事件研究（2024-2026）：按关键词分类，测 T+1 开盘买入后 1-4 日超额。"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/event_anns.json"
CATS = {
    "回购": ("回购",),
    "增持": ("增持",),
    "中标合同": ("中标", "合同", "中标通知书"),
    "业绩预增": ("预增", "预盈", "业绩预告", "预计盈利"),
    "减持": ("减持",),
    "立案处罚": ("立案", "处罚", "警示函"),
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
    res = {}
    for cat, kws in CATS.items():
        events = []
        for d, rec in anns.items():
            for c, titles in rec.items():
                if any(k in t for t in titles for k in kws):
                    events.append((d, c))
        if not events:
            continue
        for h in (1, 2, 3, 4):
            ex = []
            by = {}
            for d, c in events:
                i = di.get(d)
                if i is None or i + 1 + h >= len(days):
                    continue
                ed, xd = days[i+1], days[i+1+h]
                q0 = (mkt.get(ed) or {}).get(c); q1 = (mkt.get(xd) or {}).get(c)
                if not q0 or not q1:
                    continue
                try:
                    r = float(q1["open"])/float(q0["open"]) - 1
                    ir = iopen[xd]/iopen[ed] - 1
                except (KeyError, TypeError, ValueError, ZeroDivisionError):
                    continue
                e = r - ir
                ex.append(e)
                by.setdefault(d[:4], []).append(e)
            if len(ex) < 100:
                continue
            a = np.array(ex)
            res[f"{cat}_h{h}"] = {"n": len(a), "win": round(float((a > 0).mean()*100), 1),
                                  "mean": round(float(a.mean()*100), 3),
                                  "t": round(float(a.mean()/(a.std(ddof=1)/np.sqrt(len(a)))), 2),
                                  "by_year": {y: round(float(np.mean(v)*100), 3) for y, v in sorted(by.items())}}
        k = res.get(f"{cat}_h1")
        print(f"{cat}: {k if k else 'no data'}")
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
