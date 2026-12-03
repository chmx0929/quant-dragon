#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分钟级买点：T+1 回踩 VWAP 再买（2026-11-30 实测）。

规则（当日 9:30-10:30，95 个生产信号、含成本、T+2 开盘卖）：
  · 计算当日开盘至当前 5 分钟 bar 的成交量加权均价 VWAP
  · 某根 bar 最低 <= 当时 VWAP ⇒ 按该 bar 收盘价买入
  · **10:30 仍未回踩 ⇒ 不追，当日不建仓**（追买实测 45.3%/+0.26%，回踩买 63.2%/+1.39%）
回退：5 分钟数据不可用（配额/停牌）⇒ 返回 (None, "open")，调用方用开盘价。

⚠ 已废弃：曾有一版「10:30 破位则放弃」的判决规则。它等价于「先按早盘 VWAP 成交、
   再用 10:30 信息把坏单删掉」，是未来函数；实盘口径下无增益（44.4% vs 51.6%）。

用法：
    from datahub.intraday_entry import vwap_entry
    px, method = vwap_entry("600691.SH", "20261130")
"""
from __future__ import annotations

import sys

import numpy as np


def intraday_plan(code: str, date: str) -> dict:
    """完整买点计划：{price, method, open, p1030, broken}。

    broken = 10:30 价格跌破开盘价 1%（实测这类票后续胜率仅 17%）。
    5 分钟数据不可用时返回 method="open"、broken=False（不阻断）。
    """
    out = {"price": None, "method": "open", "open": None, "p1030": None, "broken": False}
    try:
        from scripts.backtest_ab_tx import _pro
        pro = _pro()
    except Exception:  # noqa: BLE001
        return out
    d = str(date)
    try:
        bars = pro.stk_mins(ts_code=code, freq="5min",
                            start_date=f"{d[:4]}-{d[4:6]}-{d[6:]} 09:30:00",
                            end_date=f"{d[:4]}-{d[4:6]}-{d[6:]} 15:00:00")
    except Exception:  # noqa: BLE001
        return out
    if bars is None or len(bars) == 0:
        return out
    bars = bars.sort_values("trade_time")
    cut = bars[bars["trade_time"] <= f"{d[:4]}-{d[4:6]}-{d[6:]} 10:30:00"]
    if len(cut) == 0:
        return out
    vol = cut["vol"].astype(float).values
    close = cut["close"].astype(float).values
    low = cut["low"].astype(float).values
    if np.sum(vol) <= 0:
        return out
    o = float(cut.iloc[0]["open"]) if "open" in cut.columns else float(close[0])
    p1030 = float(close[-1])
    # ★ 2026-11-30：用**滚动 VWAP**（分时图上看到的均价线），不用全窗口均价。
    #   全窗口 VWAP 会用到后面的 bar ≠ 当时可见信息（未来函数）。
    cum_v = np.cumsum(close * vol)
    cum_w = np.cumsum(vol)
    vwap_run = cum_v / np.maximum(cum_w, 1e-9)
    hit, kind = None, None
    for k in range(len(cut)):
        if low[k] <= vwap_run[k]:
            hit = float(close[k])
            prev_above = (close[k-1] > vwap_run[k-1]) if k > 0 else (o > vwap_run[k])
            # A 回踩：本来在均价线上方、跌下来碰到（21 笔：61.9% / +1.54%）
            # B 反抽：本来在下方、涨上来碰到（74 笔：47.3% / +0.23%）
            kind = "pullback" if prev_above else "rebound"
            break
    price = hit if hit else p1030
    method = "vwap" if (hit and kind == "pullback") else ("rebound" if (hit and kind == "rebound") else "1030")
    out.update({"price": price, "method": method, "open": o, "p1030": p1030,
                "broken": bool(o > 0 and p1030 < o * 0.99), "kind": kind})
    return out


def vwap_entry(code: str, date: str):
    """返回 (price, method)；method ∈ {"vwap", "1030", "open"}。"""
    try:
        from scripts.backtest_ab_tx import _pro
        pro = _pro()
    except Exception:  # noqa: BLE001
        return None, "open"
    d = str(date)
    try:
        bars = pro.stk_mins(ts_code=code, freq="5min",
                            start_date=f"{d[:4]}-{d[4:6]}-{d[6:]} 09:30:00",
                            end_date=f"{d[:4]}-{d[4:6]}-{d[6:]} 15:00:00")
    except Exception:  # noqa: BLE001
        return None, "open"
    if bars is None or len(bars) == 0:
        return None, "open"
    bars = bars.sort_values("trade_time")
    try:
        cut = bars[bars["trade_time"] <= f"{d[:4]}-{d[4:6]}-{d[6:]} 10:30:00"]
    except Exception:  # noqa: BLE001
        cut = bars
    if len(cut) == 0:
        return None, "open"
    vol = cut["vol"].astype(float).values
    close = cut["close"].astype(float).values
    low = cut["low"].astype(float).values
    if np.sum(vol) <= 0:
        return None, "open"
    vwap = float(np.sum(close * vol) / np.sum(vol))
    for k in range(len(cut)):
        if low[k] <= vwap:
            return float(close[k]), "vwap"
    return float(close[-1]), "1030"
