#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取开盘集合竞价数据（Tushare stk_auction_o），覆盖回测区间。

每个交易日一次调用，返回全市场竞价 OHLC（open/high/low/close/vwap/vol/amount）。
落盘 data/auction/auction_o.pkl：{date: {code: {o,h,l,c,vol,amt,vwap}}}
支持断点续跑（已有日期跳过）。
"""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "auction" / "auction_o.pkl"


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    mkt = pickle.loads(sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(str(k) for k in mkt)
    data = {}
    if OUT.exists():
        try:
            data = pickle.loads(OUT.read_bytes())
        except Exception:  # noqa: BLE001
            data = {}
    todo = [d for d in days if d not in data]
    print(f"总 {len(days)} 天，已有 {len(data)}，待拉 {len(todo)}", flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    ok = fail = 0
    for n, d in enumerate(todo, 1):
        try:
            df = pro.stk_auction_o(trade_date=d)
        except Exception as exc:  # noqa: BLE001
            fail += 1
            print(f"  {d} 失败 {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            time.sleep(0.3)
            continue
        if df is None or not len(df):
            fail += 1
            continue
        day = {}
        for _, r in df.iterrows():
            try:
                day[str(r["ts_code"])] = {
                    "o": float(r["open"]), "h": float(r["high"]), "l": float(r["low"]),
                    "c": float(r["close"]), "vol": float(r["vol"]), "amt": float(r["amount"]),
                    "vwap": float(r["vwap"]),
                }
            except (TypeError, ValueError):
                continue
        data[d] = day
        ok += 1
        if n % 50 == 0:
            OUT.write_bytes(pickle.dumps(data))
            print(f"  {n}/{len(todo)} 已存（{d}，{len(day)} 只）", flush=True)
        time.sleep(0.08)
    OUT.write_bytes(pickle.dumps(data))
    print(f"[done] 新增 {ok} 天，失败 {fail} 天，总计 {len(data)} 天 → {OUT}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
