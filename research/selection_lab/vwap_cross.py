#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""区分两种「碰到均价线」：从上往下回踩 vs 从下往上反抽，分别看后续收益。

对每个信号，取 9:30-10:30 的 5 分钟 bar，滚动计算 VWAP；
找到第一根 low <= 滚动 VWAP 的 bar，用它的收盘价作为买价；
按「碰到前一根收盘价相对 VWAP 的位置」分成两类：
  A 回踩（前一根在 VWAP 上方）—— 本来在该价上方，跌下来碰到
  B 反抽（前一根在 VWAP 下方）—— 本来在下方，涨上来碰到
出场 T+2 开盘，超额相对上证。
输出：research/selection_lab/vwap_cross.py
"""
from __future__ import annotations
import json, pickle, sys, time
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
SRC = ROOT / "research/selection_lab/min_entry.json"
OUT = ROOT / "research/selection_lab/vwap_cross.json"
COST = 0.0026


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
        exitp = float(q1["open"])
        ir = iopen[xd]/iopen[ed] - 1
        try:
            bars = pro.stk_mins(ts_code=r["code"], freq="5min",
                                start_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 09:30:00",
                                end_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 10:30:00")
            time.sleep(0.05)
        except Exception:  # noqa: BLE001
            continue
        if bars is None or bars.empty:
            continue
        bars = bars.sort_values("trade_time").reset_index(drop=True)
        vol = bars["vol"].astype(float).values
        cl = bars["close"].astype(float).values
        lo = bars["low"].astype(float).values
        cum_v = np.cumsum(cl * vol)
        cum_w = np.cumsum(vol)
        vwap = cum_v / np.maximum(cum_w, 1e-9)
        kind = None
        entry = None
        for k in range(len(bars)):
            if lo[k] <= vwap[k]:
                prev_above = (cl[k-1] > vwap[k-1]) if k > 0 else (bars.iloc[0]["open"] > vwap[k])
                kind = "A_回踩" if prev_above else "B_反抽"
                entry = float(cl[k])
                break
        if entry is None or entry <= 0:
            continue
        ex = exitp/entry - 1 - COST - ir
        out.append({"date": r["date"], "code": r["code"], "kind": kind, "ex": ex})
        if n % 25 == 0:
            print(f"  {n}/{len(rows)}", flush=True)

    res = {}
    for kind in ("A_回踩", "B_反抽"):
        v = np.array([o["ex"] for o in out if o["kind"] == kind])
        if len(v):
            res[kind] = {"n": len(v), "ex_win": round(float((v > 0).mean()*100), 1),
                         "ex_mean": round(float(v.mean()*100), 3),
                         "cum": round(float((1+v/3).prod()-1)*100, 2)}
    v = np.array([o["ex"] for o in out])
    res["ALL"] = {"n": len(v), "ex_win": round(float((v > 0).mean()*100), 1),
                  "ex_mean": round(float(v.mean()*100), 3)}
    OUT.write_text(json.dumps({"results": res, "rows": out}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
