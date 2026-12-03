# -*- coding: utf-8 -*-
"""个股量价因子：**纯函数**，输入数组 + 当日下标，输出标量。

口径声明（与 2026-11-12 之前 `scripts/excess_model.py::_build_rows` 逐位一致）
--------------------------------------------------------------------------
- 均额/均量窗口**不含当日**：`a5 = mean(amt[p-5:p])`、`a20 = mean(amt[p-20:p])`；
- 动量与均线**含当日**：`ma20 = mean(close[p-19:p+1])`；
- 波动率用**样本标准差**（`statistics.stdev`，分母 n-1），
  偏度用**总体三阶矩**（分母 n）——两者口径不同是历史事实，不要「顺手统一」，
  否则会改变已训练模型的输入分布；
- 所有除零分支都返回显式默认值（0 / 1 / 0.5 / 50），与线上原实现一致。

调用方必须保证下标合法（`p >= 20`、`len(cl) > p`）；本模块不做窗口校验，
以免把「窗口不足」和「数据缺失」混为一谈。
"""
from __future__ import annotations

import math
import statistics
from typing import Sequence


def ma(closes: Sequence[float], p: int, n: int = 20) -> float:
    """含当日 n 日简单均线。"""
    return sum(closes[p - n + 1:p + 1]) / n


def dist_ma_pct(closes: Sequence[float], p: int, n: int = 20,
                ma_value: float | None = None) -> float:
    """收盘价相对 n 日均线的偏离（%）。均线为 0 时返回 0。

    `ma_value` 可由调用方传入已算好的均线，避免同一行重复求和。
    """
    m = ma(closes, p, n) if ma_value is None else ma_value
    return (closes[p] / m - 1) * 100 if m else 0.0


def mean_amount(amounts: Sequence[float], p: int, n: int) -> float:
    """前 n 日均额（**不含当日**）。"""
    return sum(amounts[p - n:p]) / n


def vol_ratio(amounts: Sequence[float], p: int) -> float:
    """当日成交额 / 前 5 日均额；分母为 0 时返回 1.0。"""
    a5 = mean_amount(amounts, p, 5)
    return amounts[p] / a5 if a5 else 1.0


def close_position(closes: Sequence[float], highs: Sequence[float],
                   lows: Sequence[float], p: int) -> float:
    """收盘在当日振幅中的位置；一字板（振幅 0）返回 0.5。"""
    span = highs[p] - lows[p]
    return (closes[p] - lows[p]) / span if span > 0 else 0.5


def momentum(closes: Sequence[float], p: int, n: int) -> float:
    """n 日动量（%）；基准价为 0 时返回 0。"""
    base = closes[p - n]
    return (closes[p] / base - 1) * 100 if base else 0.0


def daily_returns(closes: Sequence[float], p: int, n: int = 20) -> list[float]:
    """含当日的最近 n 个日收益率。"""
    return [closes[j] / closes[j - 1] - 1 for j in range(p - n + 1, p + 1)]


def realized_vol(closes: Sequence[float], p: int, n: int = 20) -> float:
    """n 日已实现波动（样本标准差，%）。"""
    rets = daily_returns(closes, p, n)
    return statistics.stdev(rets) * 100 if len(rets) > 1 else 0.0


def skewness(closes: Sequence[float], p: int, n: int = 20) -> float:
    """n 日日收益偏度（总体三阶矩，分母 n）。波动为 0 时返回 NaN。"""
    rets = daily_returns(closes, p, n)
    if len(rets) < 2:
        return float("nan")
    sd = statistics.stdev(rets)
    if not sd:
        return float("nan")
    m = statistics.fmean(rets)
    return sum(((x - m) / sd) ** 3 for x in rets) / len(rets)


def rsi(closes: Sequence[float], p: int, period: int = 14) -> float:
    """RSI（Wilder 的简单均值版本，与原实现一致）；无波动时返回 50。"""
    gains = sum(max(closes[j] - closes[j - 1], 0) for j in range(p - period + 1, p + 1))
    losses = sum(max(closes[j - 1] - closes[j], 0) for j in range(p - period + 1, p + 1))
    total = gains + losses
    return 100 * gains / total if total else 50.0


def boll_position(closes: Sequence[float], p: int, ma20: float, n: int = 20) -> float:
    """布林带内位置：0=下轨，0.5=中轨，1=上轨；带宽为 0 时返回 0.5。"""
    sd = statistics.stdev(closes[p - n + 1:p + 1])
    if not sd:
        return 0.5
    return (closes[p] - (ma20 - 2 * sd)) / (4 * sd)


def new_high(closes: Sequence[float], p: int, n: int = 20) -> float:
    """是否创 n 日新高（含当日窗口最大值）。"""
    return 1.0 if closes[p] >= max(closes[p - n + 1:p + 1]) else 0.0


def amount_ratio(amounts: Sequence[float], p: int) -> float:
    """前 5 日均额 / 前 20 日均额；分母为 0 时返回 1.0。"""
    a5 = mean_amount(amounts, p, 5)
    a20 = mean_amount(amounts, p, 20)
    return a5 / a20 if a20 else 1.0


def log_amount(amounts: Sequence[float], p: int) -> float:
    """20 日均额的对数，下限 1.0，避免 log(0)。"""
    return math.log(max(mean_amount(amounts, p, 20), 1.0))
