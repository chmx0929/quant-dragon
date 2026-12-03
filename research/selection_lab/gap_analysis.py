#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按「建仓日大盘跳空」分组，看策略在跳空高开日是否吃亏。"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
ROWS = ROOT / "research/selection_lab/min_entry.json"

def main() -> int:
    d = json.loads(ROWS.read_text(encoding="utf-8").replace("NaN", "null"))
    rows = d.get("rows") or d.get("result", {}).get("rows") or []
    if not rows:
        print("no rows"); return 2
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    iclose = {str(r["trade_date"]): float(r["close"]) for _, r in idx.iterrows()}
    di = {x: i for i, x in enumerate(days)}
    out = []
    for r in rows:
        i = di.get(r["date"])
        if i is None or i + 1 >= len(days):
            continue
        ed = days[i+1]
        gap = iopen[ed]/iclose[r["date"]] - 1 if iclose.get(r["date"]) and iopen.get(ed) else np.nan
        if gap != gap:
            continue
        ed2, xd2 = days[i+1], days[i+2] if i+2 < len(days) else (days[i+1], days[i+1])
        ir = iopen.get(xd2, 0)/iopen.get(ed2, 1) - 1 if i+2 < len(days) else 0.0
        out.append((gap, r.get("ret_open"), ir))
    out.sort()
    print("n", len(out))
    buckets = [(-9, -0.005), (-0.005, 0), (0, 0.005), (0.005, 0.01), (0.01, 9)]
    for lo, hi in buckets:
        sub = [(g, ret, ir) for g, ret, ir in out if lo <= g < hi]
        if not sub:
            continue
        rets = np.array([x[1] for x in sub if x[1] is not None])
        exs = np.array([x[1] - x[2] for x in sub if x[1] is not None])
        print(f"gap[{lo:+.3f},{hi:+.3f}) n={len(sub):3d} 平均收益 {rets.mean()*100:+.2f}% "
              f"平均超额 {exs.mean()*100:+.2f}% 胜率 {(exs>0).mean()*100:.1f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
