#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修正版买点回测（2026-11-30）：**先 10:30 判定，再买入**，杜绝「先买后判」的未来函数。

规则：
  R1 10:30 价买入（无条件）
  R2 10:30 未破位（>= 开盘价×0.99）才买，买 10:30 价
  R3 10:30 未破位才买，且买「10:30 之后首次回踩当日 VWAP」的价格；11:30 前没回踩则按 10:30 价
  R0 开盘价买入（对照）
出场：T+2 开盘；超额 = 个股收益 − 上证同期；含成本
样本：低吸 95 个生产信号（2025-2026）
输出：research/selection_lab/entry_fix.json
"""
from __future__ import annotations
import json, pickle, sys, time
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
SRC = ROOT / "research/selection_lab/min_entry.json"
OUT = ROOT / "research/selection_lab/entry_fix.json"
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
        e_open = float(q0["open"]); exitp = float(q1["open"])
        if e_open <= 0 or exitp <= 0:
            continue
        ir = iopen[xd]/iopen[ed] - 1
        try:
            bars = pro.stk_mins(ts_code=r["code"], freq="5min",
                                start_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 09:30:00",
                                end_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 15:00:00")
            time.sleep(0.05)
        except Exception:  # noqa: BLE001
            continue
        if bars is None or bars.empty:
            continue
        bars = bars.sort_values("trade_time")
        t1030 = f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 10:30:00"
        t1130 = f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 11:30:00"
        cut = bars[bars.trade_time <= t1030]
        if cut.empty:
            continue
        p1030 = float(cut.iloc[-1]["close"])
        vol = cut["vol"].astype(float).values
        cl = cut["close"].astype(float).values
        vwap1030 = float((cl*vol).sum()/vol.sum()) if vol.sum() > 0 else e_open
        broken = p1030 < e_open*0.99
        # 10:30 之后到 11:30 的 VWAP 回踩
        after = bars[(bars.trade_time > t1030) & (bars.trade_time <= t1130)]
        hit_after = None
        if not after.empty:
            va = after["vol"].astype(float).values
            ca = after["close"].astype(float).values
            la = after["low"].astype(float).values
            vwap_a = float((ca*va).sum()/va.sum()) if va.sum() > 0 else vwap1030
            hit_after = next((float(ca[k]) for k in range(len(after)) if la[k] <= vwap_a), None)
        rec = {
            "ex_open": exitp/e_open - 1 - COST - ir,
            "ex_1030": exitp/p1030 - 1 - COST - ir,
            "ex_1030_skip": None if broken else exitp/p1030 - 1 - COST - ir,
            "ex_vwap_after_skip": None if broken else exitp/(hit_after if hit_after else p1030) - 1 - COST - ir,
        }
        out.append(rec)
        if n % 25 == 0:
            print(f"  {n}/{len(rows)}", flush=True)

    res = {}
    for k in ("ex_open", "ex_1030", "ex_1030_skip", "ex_vwap_after_skip"):
        v = np.array([r[k] for r in out if r.get(k) is not None])
        if len(v):
            res[k] = {"n": len(v), "ex_win": round(float((v > 0).mean()*100), 1),
                      "ex_mean": round(float(v.mean()*100), 3),
                      "cum": round(float((1+v/3).prod()-1)*100, 2)}
    OUT.write_text(json.dumps({"generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                               "results": res}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
