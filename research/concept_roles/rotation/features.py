"""按收盘时点计算股票和市场特征。原价开盘与交易资格独立供撮合，不参与排序。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd

from .common import START
from .rules import ENTRY, GAPS, MARKET, RANK, TIMEOUT


def ret(x, n):
    out = np.full_like(x, np.nan)
    out[n:] = np.round(x[n:] / x[:-n] - 1.0, 10)
    return out


def lag(x, n=1):
    out = np.full_like(x, np.nan)
    out[n:] = x[:-n]
    return out


def rolling(x, n, how="mean"):
    return getattr(pd.DataFrame(x).rolling(n), how)().to_numpy()


def market_gates(p):
    live = p.available & np.isfinite(p.ret)
    up = ((p.ret > 1e-10) & live).sum(axis=1)
    b = up / np.maximum(live.sum(axis=1), 1)
    index = p.market
    ma20 = pd.Series(index).rolling(20).mean().to_numpy()
    ma60 = pd.Series(index).rolling(60).mean().to_numpy()
    flags = np.column_stack(
        [
            np.ones_like(b, bool),
            b <= 0.25,
            b <= 0.40,
            index >= ma20,
            ret(index, 3) <= -0.02,
            (lag(b) <= 0.35) & (b > 0.50),
            b <= 0.20,
            b <= 0.30,
            b <= 0.35,
            b <= 0.50,
            index >= ma60,
            ret(index, 5) >= -0.07,
            index < ma20,
            b <= 0.15,
            b <= 0.45,
        ]
    )
    if flags.shape[1] != len(MARKET):
        raise ValueError("市场字典不符")
    return flags, b


def prices(p):
    """列为可卖开盘、开盘、盯市、资格、收盘、三条均线、开盘涨幅、收阳。

    原价以分为单位。开盘相对参考昨收的涨幅基点取整数下界，严格低于门槛才买。
    """
    bars = np.empty((*p.valid.shape, 10), dtype=np.float64)
    bars[:, :, 0] = np.where(p.sell, p.aopen, 0.0)
    bars[:, :, 1] = p.aopen
    bars[:, :, 2] = p.mark
    bars[:, :, 3] = np.where(p.delisted, -1, p.valid)
    bars[:, :, 4] = p.adj
    for col, n in enumerate((5, 10, 20), 5):
        bars[:, :, col] = rolling(p.adj, n)
    cent = np.rint(np.nan_to_num(p.open, nan=0.0) * 100).astype(np.int64)
    ref = np.rint(np.nan_to_num(p.pre_close, nan=0.0) * 100).astype(np.int64)
    bars[:, :, 8] = np.where(
        p.buy & (ref > 0), ((cent - ref) * 10000) // np.maximum(ref, 1), 99999
    )
    bars[:, :, 9] = p.close > p.open
    return bars


def prepare(p, *, seed=1719, bars=None):
    z = SimpleNamespace(p=p)
    z.gates, z.breadth = market_gates(p)
    z.bars = prices(p) if bars is None else bars
    z.daily = (
        z.bars,
        z.gates,
        p.weekday,
        p.years,
        np.asarray(GAPS, np.int32),
        np.asarray(TIMEOUT, np.int32),
    )
    z.first = p.pos[START]
    z.invalid = np.maximum.accumulate(
        np.where(p.suitable, -1, np.arange(len(p.days), dtype=np.int32)[:, None]),
        axis=0,
    )
    r1, r3, r5, r20 = (ret(p.mark, n) for n in (1, 3, 5, 20))
    z.r1 = r1
    avg = lag(rolling(p.amount, 20))
    v = np.round(p.amount / avg, 8)
    std = np.maximum(0.002, rolling(r1, 20, "std"))
    ma5, ma20 = z.bars[:, :, 5], z.bars[:, :, 7]
    lo = rolling(p.mark, 120, "min")
    hi = rolling(p.mark, 120, "max")
    year = rolling(p.mark, 250, "max")
    low_third = 3 * (p.adj - lo) <= hi - lo + 1e-10
    loc = np.divide(
        p.close - p.low, p.high - p.low, out=np.zeros_like(p.low), where=p.high > p.low
    )
    green = p.close > p.open
    z.eligible = (
        p.available
        & (p.amount >= 30_000)
        & (avg >= 50_000)
        & np.isfinite(r20)
        & np.isfinite(std)
        & (p.circ_mv > 0)
    )
    z.eligible[: z.first] = False
    z.rank = np.empty((len(RANK), *p.valid.shape), np.float32)
    for k, values in enumerate(
        [
            -r5,
            -r1,
            r20,
            -std,
            avg,
            -v,
            -r3 / std,
            None,
            None,
            -p.circ_mv,
            -r20,
            -r3,
            std,
            r5,
        ]
    ):
        z.rank[k] = (
            0 if values is None else np.nan_to_num(np.round(values, 8), nan=-1e15)
        )
    z.rank[-1] = np.random.default_rng(seed).random(p.valid.shape, dtype=np.float32)
    z.flags = np.zeros(p.valid.shape, np.uint32)

    def put(k, mask):
        z.flags[mask] |= np.uint32(1 << k)

    put(0, z.eligible)
    put(1, r1 <= -0.03)
    put(2, r3 <= -0.05)
    put(3, r5 <= -0.08)
    put(4, (v <= 0.7) & (p.close < p.open))
    put(
        5,
        (p.adj >= ma20 - 1e-10)
        & (p.adj <= ma20 * 1.03 + 1e-10)
        & (ma20 > lag(ma20, 3) + 1e-10),
    )
    put(6, low_third & green)
    put(7, (p.adj > ma5 + 1e-10) & (lag(p.adj) <= lag(ma5) + 1e-10))
    put(8, p.adj > lag(rolling(p.mark, 20, "max")) + 1e-10)
    put(9, low_third)
    put(10, p.adj <= year * 0.50 + 1e-10)
    put(11, 3 * p.adj <= year + 1e-10)
    # 12、19、23 需要最近一次匹配的同涨群，在 build_sparse 中追加。
    put(13, (v >= 1.5) & (loc >= 0.75 - 1e-10) & (r1 > 0))
    put(14, v <= 0.8)
    put(15, r3 <= -0.03)
    put(16, r3 <= -0.07)
    put(17, low_third & (v <= 0.8))
    put(18, r5 <= -0.05)
    put(
        20,
        3 * p.adj
        <= 2 * rolling(p.mark, 20, "min") + rolling(p.mark, 20, "max") + 1e-10,
    )
    put(21, (r5 <= -0.05) & (v <= 0.85))
    put(22, (lag(r3) <= -0.05) & (r1 > 0))
    if len(ENTRY) != 24:
        raise ValueError("候选条件字典变化")
    return z
