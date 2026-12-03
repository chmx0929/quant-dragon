#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上证择时系统（用户口径）：多头入场 + 多重退场，2019-2026。

入场：当日涨幅 > 2.3% 且 收盘 > MA7
退场（任一）：
  · 当日跌幅 > 2.3%
  · 收盘跌破 MA7
  · 收盘跌破 MA28
  · 放量下跌（跌幅<0 且 量 > 1.2×前5日均量）
输出：research/rebuild/sse_timing.json
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT = ROOT / "research/rebuild/sse_timing.json"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20190101")
    ap.add_argument("--end", default="20261127")
    ap.add_argument("--drop", type=float, default=2.3)
    ap.add_argument("--entry-ma", type=int, default=1, help="1=要求站上MA7")
    ap.add_argument("--exit-set", default="all", choices=("all", "ma28", "ma7", "drop"))
    a = ap.parse_args()
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    df = pro.index_daily(ts_code="000001.SH", start_date=a.start, end_date=a.end).sort_values("trade_date")
    d = df.reset_index(drop=True)
    close = d["close"].astype(float).values
    high = d["high"].astype(float).values
    low = d["low"].astype(float).values
    pct = d["pct_chg"].astype(float).values
    vol = d["vol"].astype(float).values
    n = len(d)
    ma7 = np.full(n, np.nan); ma28 = np.full(n, np.nan)
    for i in range(7, n):
        ma7[i] = close[i-7:i].mean()
    for i in range(28, n):
        ma28[i] = close[i-28:i].mean()
    vma5 = np.full(n, np.nan)
    for i in range(5, n):
        vma5[i] = vol[i-5:i].mean()

    pos = False; entry_i = None
    trades = []
    curve = [1.0]; equity = 1.0
    for i in range(30, n):
        if not pos:
            _ok = pct[i] > a.drop and (not a.entry_ma or (np.isfinite(ma7[i]) and close[i] > ma7[i]))
            if _ok:
                pos = True; entry_i = i
                equity_next = 1.0
        if pos:
            # 当日收益（持仓从上一日收盘到今天收盘）
            if i > entry_i:
                equity *= close[i]/close[i-1]
            if i > entry_i:
                reason = None
                if a.exit_set == "all":
                    if pct[i] < -a.drop:
                        reason = "跌超2.3%"
                    elif close[i] < ma7[i]:
                        reason = "破MA7"
                    elif close[i] < ma28[i]:
                        reason = "破MA28"
                    elif pct[i] < 0 and np.isfinite(vma5[i]) and vol[i] > 1.2*vma5[i]:
                        reason = "放量下跌"
                elif a.exit_set == "ma28":
                    if pct[i] < -a.drop or close[i] < ma28[i]:
                        reason = "跌超或破MA28"
                elif a.exit_set == "ma7":
                    if close[i] < ma7[i]:
                        reason = "破MA7"
                else:
                    if pct[i] < -a.drop:
                        reason = "跌超2.3%"
                if reason:
                    trades.append({"entry": str(d.iloc[entry_i]["trade_date"]),
                                   "exit": str(d.iloc[i]["trade_date"]),
                                   "ret": float(close[i]/close[entry_i]-1), "reason": reason})
                    pos = False
            curve.append(equity)
        else:
            curve.append(equity)
    if pos:
        trades.append({"entry": str(d.iloc[entry_i]["trade_date"]), "exit": "持仓中",
                       "ret": float(close[-1]/close[entry_i]-1), "reason": "未平"})
    curve = np.array(curve)
    peak = np.maximum.accumulate(curve)
    mdd = float(((peak-curve)/peak).max())
    rets = np.array([t["ret"] for t in trades if t["exit"] != "持仓中"])
    bh = float(close[-1]/close[30]-1)
    # 分年
    by = {}
    for t in trades:
        if t["exit"] == "持仓中":
            continue
        by.setdefault(t["exit"][:4], []).append(t["ret"])
    yearly = {y: {"n": len(v), "mean": round(float(np.mean(v))*100, 2),
                  "win": round(float(np.mean(np.array(v) > 0))*100, 1)} for y, v in sorted(by.items())}
    res = {"start": str(d.iloc[0]["trade_date"]), "end": str(d.iloc[-1]["trade_date"]),
           "n_trades": len(rets), "win": round(float((rets > 0).mean())*100, 1) if len(rets) else None,
           "mean_ret": round(float(rets.mean())*100, 2) if len(rets) else None,
           "cum": round(float(curve[-1]-1)*100, 2), "mdd": round(mdd*100, 2),
           "buy_hold": round(bh*100, 2), "by_year": yearly,
           "reasons": {r: sum(1 for t in trades if t["reason"] == r) for r in set(t["reason"] for t in trades)}}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
