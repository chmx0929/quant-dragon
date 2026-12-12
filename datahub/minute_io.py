# -*- coding: utf-8 -*-
"""分钟数据读取助手（统一排序 / 去重 / 可选前复权）。

旧版 parquet 可能块间正序、日内倒序，增量合并后的文件会按时间升序。
   不依赖物理行序。直接按 iloc[0] 取开盘，可能误读成收盘分钟。
   统一用本模块 load_bars() 读取。

用法：
    from datahub.minute_io import load_bars
    df = load_bars("002947.SZ", "20261201")
    df = load_bars("002947.SZ", "20261201", "20261203")
    df = load_bars("002947.SZ", "20261201", adjust=True)
"""
from __future__ import annotations

import pickle
from pathlib import Path
from math import isfinite

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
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
    df = df.drop_duplicates(subset=["trade_time"], keep="last").sort_values("trade_time")
    if adjust and not df.empty:
        # 与日线共享日期→证券→因子结构，整份缓存最后有效因子为锚。不得混入原始价。
        with ADJ.open("rb") as fh:
            daily = pickle.load(fh)
        adj = {d: float(row[code]) for d, row in daily.items() if code in row}
        dates = df["trade_time"].dt.strftime("%Y%m%d")
        if not adj or not all(isfinite(f) and f > 0 for f in adj.values()):
            raise ValueError(f"{code} 复权因子缺失或无效")
        fac = dates.map(adj) / adj[max(adj)]
        if fac.isna().any():
            raise ValueError(f"{code} 缺少 {dates[fac.isna()].iloc[0]} 复权因子")
        for c in ("open", "high", "low", "close"):
            if c in df.columns:
                df[c] = df[c].astype("float64") * fac.to_numpy()
    return df.reset_index(drop=True)


def tail30_return(bars: pd.DataFrame, day: str) -> float | None:
    """P01 冻结口径为最后 30 根分钟线的首尾收盘价之比，时间戳为分钟结束时间。"""
    if bars is None or len(bars) < 200:
        return None
    times = pd.to_datetime(bars["trade_time"])
    start = pd.Timestamp(day, tz=times.dt.tz)
    prices = pd.Series(bars["close"].to_numpy(), index=times)
    prices = prices[~prices.index.duplicated(keep="last")]
    end = start + pd.Timedelta(hours=15)
    prices = prices[(prices.index >= start) & (prices.index <= end)]
    if len(prices) < 200:
        return None
    # 缺尾盘时不可把 14:45 等截断快照当收盘，或用前日、盘后报价补齐。
    tail = prices.reindex(pd.date_range(end=end, periods=30, freq="min"))
    values = pd.to_numeric(tail, errors="coerce").to_numpy(dtype=float)
    if not all(isfinite(x) and x > 0 for x in values):
        return None
    return float((values[-1] / values[0] - 1) * 100)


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
