# -*- coding: utf-8 -*-
"""抓取空仓资金替代工具的日线（ETF）：纳指100 / 纳指科技 / 国债 / 货币。

用 Tushare fund_daily（ETF 场内日线），存 data/etf/cash_alt.pkl。
用法：python scripts/fetch_cash_alt.py
"""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "etf" / "cash_alt.pkl"
CODES = {
    "513300.SH": "纳指100ETF(华夏)",
    "159509.SZ": "纳指科技ETF",
    "513100.SH": "纳指ETF(国泰)",
    "511010.SH": "国债ETF",
    "511880.SH": "银华日利(货币)",
}


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    data = {}
    try:
        data = pickle.loads(OUT.read_bytes())
    except Exception:
        data = {}
    for code, name in CODES.items():
        try:
            df = pro.fund_daily(ts_code=code, start_date="20220101", end_date="20261231")
        except Exception as exc:
            print(f"{code} {name} 拉取失败 {type(exc).__name__}: {exc}")
            continue
        if df is None or not len(df):
            print(f"{code} {name} 无数据")
            continue
        df = df.sort_values("trade_date")
        data[code] = {"name": name,
                      "close": {str(r["trade_date"]): float(r["close"]) for _, r in df.iterrows()},
                      "open": {str(r["trade_date"]): float(r["open"]) for _, r in df.iterrows()}}
        d0, d1 = str(df["trade_date"].iloc[0]), str(df["trade_date"].iloc[-1])
        print(f"{code} {name}: {len(df)} 天 {d0}~{d1}")
        time.sleep(0.1)
    OUT.write_bytes(pickle.dumps(data))
    print("[done]", len(data), "个 →", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
