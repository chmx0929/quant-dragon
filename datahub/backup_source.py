# -*- coding: utf-8 -*-
"""备用数据源适配层（东财/腾讯/新浪），Tushare 到期后的兜底。

设计：**多源回退**，任一源可用即可产出当日 bar：
  daily(trade_date)       日线快照：东财 → 腾讯批量行情（一定可用）
  fund_daily(trade_date)  ETF 快照：东财 → 腾讯批量行情
  limit_list(trade_date)  涨停池：东财（失败返回空表，不阻断主流程）
  realtime(codes)         实时行情：腾讯

输出统一为 DataFrame，列与 Tushare 对齐：
  ts_code, trade_date, open, high, low, close, pre_close, pct_chg, vol, amount
"""
from __future__ import annotations
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))

COLS = ["ts_code", "trade_date", "open", "high", "low", "close", "pre_close", "pct_chg", "vol", "amount"]


def _ts(code: str) -> str:
    if "." in code:
        return code
    return f"{code}.SH" if code[0] in ("6", "5") else f"{code}.SZ"


def _ak():
    import akshare as ak
    return ak


def _from_tencent(trade_date: str, codes: list[str] | None = None) -> pd.DataFrame:
    """腾讯批量行情合成当日 bar（最稳的兜底源）。"""
    from datahub.realtime import fetch_quotes
    import pickle
    if not codes:
        mkt = pickle.loads(sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
        codes = list(mkt[sorted(mkt)[-1]])
    q, _ = fetch_quotes(codes)
    rows = []
    for c, v in q.items():
        px, pc = float(v.get("price") or 0), float(v.get("pre_close") or 0)
        if px <= 0:
            continue
        rows.append({"ts_code": c, "trade_date": trade_date,
                     "open": float(v.get("open") or px), "high": float(v.get("high") or px),
                     "low": float(v.get("low") or px), "close": px, "pre_close": pc,
                     "pct_chg": (px / pc - 1) * 100 if pc > 0 else 0.0,
                     "vol": float(v.get("vol") or 0),
                     "amount": float(v.get("amount_wan") or 0) * 10.0})
    return pd.DataFrame(rows, columns=COLS)


def daily(trade_date: str) -> pd.DataFrame:
    try:
        ak = _ak()
        df = ak.stock_zh_a_spot_em()
        if df is not None and len(df) > 1000:
            out = pd.DataFrame({
                "ts_code": df["代码"].map(_ts), "trade_date": trade_date,
                "open": pd.to_numeric(df["今开"], errors="coerce"),
                "high": pd.to_numeric(df["最高"], errors="coerce"),
                "low": pd.to_numeric(df["最低"], errors="coerce"),
                "close": pd.to_numeric(df["最新价"], errors="coerce"),
                "pre_close": pd.to_numeric(df["昨收"], errors="coerce"),
                "pct_chg": pd.to_numeric(df["涨跌幅"], errors="coerce"),
                "vol": pd.to_numeric(df["成交量"], errors="coerce"),
                "amount": pd.to_numeric(df["成交额"], errors="coerce"),
            }).dropna(subset=["close"])
            if len(out) > 1000:
                print(f"[backup_source] 日线来自 东财（{len(out)} 行）", file=sys.stderr)
                return out
    except Exception as exc:  # noqa: BLE001
        print(f"[backup_source] 东财日线失败（{type(exc).__name__}），回退腾讯", file=sys.stderr)
    out = _from_tencent(trade_date)
    print(f"[backup_source] 日线来自 腾讯（{len(out)} 行）", file=sys.stderr)
    return out


def fund_daily(trade_date: str) -> pd.DataFrame:
    try:
        ak = _ak()
        df = ak.fund_etf_spot_em()
        if df is not None and len(df) > 100:
            out = pd.DataFrame({
                "ts_code": df["代码"].map(_ts), "trade_date": trade_date,
                "open": pd.to_numeric(df["今开"], errors="coerce"),
                "high": pd.to_numeric(df["最高"], errors="coerce"),
                "low": pd.to_numeric(df["最低"], errors="coerce"),
                "close": pd.to_numeric(df["最新价"], errors="coerce"),
                "pre_close": pd.to_numeric(df["昨收"], errors="coerce"),
                "pct_chg": pd.to_numeric(df["涨跌幅"], errors="coerce"),
                "vol": pd.to_numeric(df["成交量"], errors="coerce"),
                "amount": pd.to_numeric(df["成交额"], errors="coerce"),
            }).dropna(subset=["close"])
            if len(out) > 100:
                return out
    except Exception as exc:  # noqa: BLE001
        print(f"[backup_source] 东财 ETF 失败（{type(exc).__name__}），回退腾讯", file=sys.stderr)
    import pickle, json
    etf = pickle.loads((ROOT / "data" / "etf" / "industry_etf.pkl").read_bytes())
    codes = [v["code"] for v in etf.values() if v.get("code")]
    return _from_tencent(trade_date, codes)


def limit_list(trade_date: str) -> pd.DataFrame:
    try:
        ak = _ak()
        df = ak.stock_zt_pool_em(date=trade_date)
        if df is None or not len(df):
            return pd.DataFrame(columns=["ts_code", "trade_date", "name", "limit", "pct_chg"])
        return pd.DataFrame({"ts_code": df["代码"].map(_ts), "trade_date": trade_date,
                             "name": df.get("名称"),
                             "limit": "涨停",
                             "pct_chg": pd.to_numeric(df.get("涨跌幅"), errors="coerce")})
    except Exception as exc:  # noqa: BLE001
        print(f"[backup_source] 涨停池失败（{type(exc).__name__}）：返回空表，不阻断", file=sys.stderr)
        return pd.DataFrame(columns=["ts_code", "trade_date", "name", "limit", "pct_chg"])


def realtime(codes: list[str]) -> dict:
    from datahub.realtime import fetch_quotes
    q, _ = fetch_quotes(codes)
    return q


if __name__ == "__main__":
    print("自检：", ", ".join(f.__name__ for f in (daily, fund_daily, limit_list, realtime)))
