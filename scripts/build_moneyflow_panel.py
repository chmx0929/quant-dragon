# -*- coding: utf-8 -*-
"""构建主力资金流面板（Tushare `moneyflow` 按日批量）。

产物：`data/backtest/cache/moneyflow_<start>_<end>.pkl`
列：ts_code, trade_date, net_mf_amount（万元）+ buy_lg/sell_lg/buy_elg/sell_elg

用途：给 Ridge 提供 `net_inflow_5d` 特征（5 日累计主力净流入）。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as BP  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"


def trade_days(pro, start: str, end: str) -> list[str]:
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    return sorted(str(x) for x in cal[cal["is_open"] == 1]["cal_date"])


def main() -> int:
    start = sys.argv[1] if len(sys.argv) > 1 else "20240101"
    end = sys.argv[2] if len(sys.argv) > 2 else "20261111"
    pro = BP.TX._pro()
    days = trade_days(pro, start, end)
    out = CACHE / f"moneyflow_{start}_{end}.pkl"
    if out.exists():
        print(f"[mf] 已存在 {out.name}，跳过")
        return 0

    frames, fail = [], 0
    for i, d in enumerate(days, 1):
        try:
            df = pro.moneyflow(trade_date=d)
            if df is not None and len(df):
                keep = [c for c in ("ts_code", "net_mf_amount",
                                    "buy_lg_amount", "sell_lg_amount",
                                    "buy_elg_amount", "sell_elg_amount")
                        if c in df.columns]
                x = df[keep].copy()
                x["trade_date"] = d
                frames.append(x)
        except Exception:  # noqa: BLE001
            fail += 1
        if i % 50 == 0:
            print(f"[mf] {i}/{len(days)} 天，失败 {fail}", flush=True)
        time.sleep(0.06)      # ~16 次/秒，避开限流

    if not frames:
        print("[mf] ✗ 无数据")
        return 1
    panel = pd.concat(frames, ignore_index=True)
    panel.to_pickle(out)
    print(f"[mf] ✓ {len(panel):,} 行 → {out}")
    print(f"[mf]   日期 {panel.trade_date.min()} ~ {panel.trade_date.max()}，"
          f"股票 {panel.ts_code.nunique()}，失败 {fail} 天")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
