#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按「建仓日 10:30 时个股相对开盘的涨幅」分组：判断是否需要「已经拉起来就不追」。"""
from __future__ import annotations
import json, pickle, sys, time
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
SRC = ROOT / "research/selection_lab/min_entry.json"

def main() -> int:
    d = json.loads(SRC.read_text(encoding="utf-8").replace("NaN", "null"))
    rows = d.get("rows") or []
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    di = {x: i for i, x in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    out = []
    for n, r in enumerate(rows, 1):
        i = di.get(r["date"])
        if i is None or i + 2 >= len(days):
            continue
        ed, xd = days[i+1], days[i+2]
        q0 = (mkt.get(ed) or {}).get(r["code"]); q1 = (mkt.get(xd) or {}).get(r["code"])
        if not q0 or not q1:
            continue
        try:
            bars = pro.stk_mins(ts_code=r["code"], freq="5min",
                                start_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 09:30:00",
                                end_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 10:30:00")
            time.sleep(0.05)
        except Exception:  # noqa: BLE001
            continue
        if bars is None or bars.empty:
            continue
        bars = bars.sort_values("trade_time")
        px = float(bars.iloc[-1]["close"])
        o = float(q0["open"])
        if o <= 0:
            continue
        mom = px/o - 1
        ex = float(q1["open"])/o - 1 - (iopen[xd]/iopen[ed] - 1)
        out.append((mom, ex))
        if n % 25 == 0:
            print(f"  {n}/{len(rows)}", flush=True)
    print("n", len(out))
    for lo, hi in ((-9, -0.01), (-0.01, 0), (0, 0.01), (0.01, 0.02), (0.02, 9)):
        sub = [ex for mom, ex in out if lo <= mom < hi]
        if sub:
            a = np.array(sub)
            print(f"10:30 相对开盘 [{lo:+.2f},{hi:+.2f}) n={len(a):3d} 平均超额 {a.mean()*100:+.2f}% 胜率 {(a>0).mean()*100:.1f}%")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
