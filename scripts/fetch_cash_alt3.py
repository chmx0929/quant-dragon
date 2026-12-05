# -*- coding: utf-8 -*-
"""抓取空仓资金候选：黄金 / 银行 / 白酒 / 消费 ETF 日线。"""
import pickle, sys, time
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
ROOT = Path(r"E:/quant-dragon")
OUT = ROOT / "data/etf/cash_alt.pkl"
CODES = {
    "518880.SH": "黄金ETF(华安)",
    "159934.SZ": "黄金ETF(易方达)",
    "512800.SH": "银行ETF",
    "512820.SH": "银行ETF龙头",
    "512690.SH": "酒ETF",
    "159928.SZ": "消费ETF",
}
from scripts.backtest_ab_tx import _pro
pro = _pro()
data = pickle.loads(OUT.read_bytes())
for code, name in CODES.items():
    try:
        df = pro.fund_daily(ts_code=code, start_date="20220101", end_date="20261231")
    except Exception as exc:
        print(code, name, "拉取失败", type(exc).__name__, flush=True); continue
    if df is None or not len(df):
        print(code, name, "无数据", flush=True); continue
    df = df.sort_values("trade_date")
    data[code] = {"name": name,
                  "close": {str(r["trade_date"]): float(r["close"]) for _, r in df.iterrows()},
                  "open": {str(r["trade_date"]): float(r["open"]) for _, r in df.iterrows()}}
    print(f"{code} {name}: {len(df)} 天 {df['trade_date'].iloc[0]}~{df['trade_date'].iloc[-1]}", flush=True)
    time.sleep(0.1)
OUT.write_bytes(pickle.dumps(data))
print("[done] 共", len(data), "只")
