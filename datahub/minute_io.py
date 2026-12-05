# -*- coding: utf-8 -*-
"""分钟数据读取助手（统一排序 / 去重 / 可选前复权）。

⚠ 重要：data/minute/by_stock/<code>.parquet 是**分块追加**的，
   每个交易日内是 15:00→09:30 **倒序**，块间按日期升序 ⇒ 整体**不是时间升序**。
   任何按 iloc[0] / iloc[-1] 或「假定单调」的用法都会读到错误时点
   （2026-12-05 已因此产生一次错误结论：把「次日开盘价」读成「当日收盘 bar 的开盘」）。
   统一用本模块 load_bars() 读取。

用法：
    from datahub.minute_io import load_bars
    df = load_bars("002947.SZ", "20261201")
    df = load_bars("002947.SZ", "20261201", "20261203")
    df = load_bars("002947.SZ", "20261201", adjust=True)
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(r"E:/quant-dragon")
MIN_DIR = ROOT / "data" / "minute" / "by_stock"
ADJ = ROOT / "data" / "adj" / "adj_factor.pkl"


def load_bars(code: str, start: str | None = None, end: str | None = None,
              adjust: bool = False) -> pd.DataFrame | None:
    """读取单只股票分钟线，返回**按时间升序**的 DataFrame（可选前复权）。"""
    p = MIN_DIR / (code.replace(".", "_") + ".parquet")
    if not p.exists():
        return None
    df = pd.read_parquet(p)
    df["trade_time"] = pd.to_datetime(df["trade_time"])
    if start:
        df = df[df["trade_time"] >= pd.Timestamp(f"{start[:4]}-{start[4:6]}-{start[6:]} 00:00")]
    if end:
        df = df[df["trade_time"] <= pd.Timestamp(f"{end[:4]}-{end[4:6]}-{end[6:]} 23:59")]
    df = df.drop_duplicates(subset=["trade_time"]).sort_values("trade_time")
    if adjust:
        try:
            import pickle
            adj = pickle.loads(ADJ.read_bytes()).get(code) or {}
            if adj:
                dates = df["trade_time"].dt.strftime("%Y%m%d")
                base = max(adj)
                fac = dates.map(lambda d: (adj.get(d) or adj.get(base)) / adj[base]).astype("float64")
                for c in ("open", "high", "low", "close"):
                    if c in df.columns:
                        df[c] = df[c].astype("float64") * fac.to_numpy()
        except Exception as exc:
            print(f"[warn] 复权失败（{type(exc).__name__}），返回原始价：{exc}")
    return df.reset_index(drop=True)


if __name__ == "__main__":
    import sys
    code = sys.argv[1] if len(sys.argv) > 1 else "002947.SZ"
    day = sys.argv[2] if len(sys.argv) > 2 else None
    d = load_bars(code, day, day)
    if d is None:
        print("无文件", code)
    else:
        print(code, len(d), "根")
        print(d.head(3).to_string(index=False))
