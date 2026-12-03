# -*- coding: utf-8 -*-
"""实验性技术信号（插件专用，不改动本地选股/回测引擎）。

为什么单独放这里
----------------
LeekBox 选股页的 MACD/KDJ/RSI/布林/量能/新高 等是浏览器端实时算的，没有历史回测。
策略页要「勾上条件 → 回测验证」，就必须在 python 端按同一口径重算；而本地
scripts/pick_v7.py 与 research/rebuild/topdown_v9.py 属于线上链路，不碰。
所以本模块只服务于 pick_lab.py / backtest_lab.py 这两个插件内的实验副本。

口径
----
输入是 (n_days, n_codes) 的矩阵（行=交易日、列=股票）：C 收盘、H 最高、L 最低、A 成交额(元)。
输出同形状 bool：True = 当日满足该信号。全部 PIT —— 第 i 行只用 <= i 的数据，
与 v7 买点同一天判定、次日开盘成交，不存在未来函数。

信号定义（与 LeekBox 的因子同名同义）：
  macdGold    DIF 上穿 DEA（12/26/9）
  kdjGold     K 上穿 D（9,3,3）
  rsiOversold RSI(14) < 30
  aboveMa60   收盘 > MA60
  volumeSurge 成交额 > 2 × 前 5 日均额（不含当日）
  newHigh60   收盘 > 前 60 日最高收盘
  upStreak    连涨 >= 3 日
  bollBreak   收盘 > 布林上轨（20, 2 sigma）
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# 顺序即漏斗层的顺序（pick_lab 里 S26..S33 与之一一对应）
SIGNAL_LABELS = {
    "macdGold": "MACD 金叉（DIF 上穿 DEA）",
    "kdjGold": "KDJ 金叉（K 上穿 D）",
    "rsiOversold": "RSI(14) < 30（超卖）",
    "aboveMa60": "站上 MA60",
    "volumeSurge": "放量 > 2× 前5日均量",
    "newHigh60": "创 60 日新高",
    "upStreak": "连涨 ≥ 3 日",
    "bollBreak": "突破布林上轨",
}


def _frame(mat: np.ndarray) -> pd.DataFrame:
    return pd.DataFrame(np.asarray(mat, dtype="float64"))


def macd_gold(C: np.ndarray, H=None, L=None, A=None) -> np.ndarray:
    df = _frame(C)
    ema12 = df.ewm(span=12, adjust=False, min_periods=12).mean()
    ema26 = df.ewm(span=26, adjust=False, min_periods=26).mean()
    dif = ema12 - ema26
    dea = dif.ewm(span=9, adjust=False, min_periods=9).mean()
    cross = (dif > dea) & (dif.shift(1) <= dea.shift(1))
    return cross.to_numpy(dtype=bool)


def kdj_gold(C: np.ndarray, H: np.ndarray, L: np.ndarray, A=None) -> np.ndarray:
    dfc, dfh, dfl = _frame(C), _frame(H), _frame(L)
    low9 = dfl.rolling(9, min_periods=9).min()
    high9 = dfh.rolling(9, min_periods=9).max()
    rsv = (dfc - low9) / (high9 - low9).replace(0.0, np.nan) * 100.0
    k = rsv.ewm(alpha=1 / 3, adjust=False, min_periods=3).mean()
    d = k.ewm(alpha=1 / 3, adjust=False, min_periods=3).mean()
    cross = (k > d) & (k.shift(1) <= d.shift(1))
    return cross.to_numpy(dtype=bool)


def rsi_oversold(C: np.ndarray, H=None, L=None, A=None, n: int = 14, thr: float = 30.0) -> np.ndarray:
    df = _frame(C)
    diff = df.diff()
    up = diff.clip(lower=0.0)
    down = (-diff).clip(lower=0.0)
    au = up.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    ad = down.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rsi = 100.0 - 100.0 / (1.0 + au / ad.replace(0.0, np.nan))
    return (rsi < thr).to_numpy(dtype=bool)


def above_ma60(C: np.ndarray, H=None, L=None, A=None) -> np.ndarray:
    df = _frame(C)
    return (df > df.rolling(60, min_periods=60).mean()).to_numpy(dtype=bool)


def volume_surge(C=None, H=None, L=None, A: np.ndarray = None, k: float = 2.0) -> np.ndarray:
    df = _frame(A)
    base = df.rolling(5, min_periods=5).mean().shift(1)
    return (df > k * base).to_numpy(dtype=bool)


def new_high60(C: np.ndarray, H=None, L=None, A=None) -> np.ndarray:
    df = _frame(C)
    prev = df.rolling(60, min_periods=60).max().shift(1)
    return (df > prev).to_numpy(dtype=bool)


def up_streak(C: np.ndarray, H=None, L=None, A=None, n: int = 3) -> np.ndarray:
    df = _frame(C)
    up = (df.diff() > 0).astype("float64")
    return (up.rolling(n, min_periods=n).sum() >= n).to_numpy(dtype=bool)


def boll_break(C: np.ndarray, H=None, L=None, A=None) -> np.ndarray:
    df = _frame(C)
    ma = df.rolling(20, min_periods=20).mean()
    sd = df.rolling(20, min_periods=20).std()
    return (df > ma + 2.0 * sd).to_numpy(dtype=bool)


_COMPUTE = {
    "macdGold": macd_gold,
    "kdjGold": kdj_gold,
    "rsiOversold": rsi_oversold,
    "aboveMa60": above_ma60,
    "volumeSurge": volume_surge,
    "newHigh60": new_high60,
    "upStreak": up_streak,
    "bollBreak": boll_break,
}


def compute(keys, C: np.ndarray, H: np.ndarray, L: np.ndarray, A: np.ndarray) -> dict:
    """按需计算选中的信号；未选中的不建矩阵（省内存）。"""
    out = {}
    for k in keys:
        fn = _COMPUTE.get(k)
        if fn is None:
            continue
        out[k] = fn(C, H, L, A)
    return out
