# -*- coding: utf-8 -*-
"""补充抓取 30 年国债 ETF 511090（及 10 年国债 511260）日线。"""
from __future__ import annotations
import pickle, sys, time
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "etf" / "cash_alt.pkl"
CODES = {"511090.SH": "30年国债ETF(鹏扬)", "511260.SH": "十年国债ETF(国泰)"}


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    data = pickle.loads(OUT.read_bytes())
    for code, name in CODES.items():
        df = pro.fund_daily(ts_code=code, start_date="20220101", end_date="20261231")
        if df is None or not len(df):
            print(code, name, "无数据")
            continue
        df = df.sort_values("trade_date")
        data[code] = {"name": name,
                      "close": {str(r["trade_date"]): float(r["close"]) for _, r in df.iterrows()},
                      "open": {str(r["trade_date"]): float(r["open"]) for _, r in df.iterrows()}}
        print(f"{code} {name}: {len(df)} 天 {df['trade_date'].iloc[0]}~{df['trade_date'].iloc[-1]}")
        time.sleep(0.1)
    OUT.write_bytes(pickle.dumps(data))
    print("[done] 共", len(data), "只")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
