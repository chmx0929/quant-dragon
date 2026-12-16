"""原策略中内置的回踩、支持、低价、高开、普通止损、情绪保护和续抱常数。"""

from copy import copy
from itertools import product

import numpy as np
import pandas as pd
from numba import njit, prange
from research.p01.roles import policy

from . import audit, design, events, kernel
from .settings import OUT, require
from .themes import rolling

ROOT = OUT / "internal"
BUY_FIELDS = (
    *design.BUY_COLS,
    "support_pct",
    "pull_low",
    "pull_high",
    "minimum_price",
    "recent",
    "floors",
    "fallback",
)
SELL_FIELDS = (
    *design.SELL_COLS,
    "volume_ratio",
    "price_ma",
    "trend",
    "extension",
    "defer_loss",
)
# 第一套与项目原卖点完全一致。前两项是个股趋势与锁定行业或概念趋势的交易日窗口。
TRENDS = (
    ((5, 10, 20), (5, 20, 60)),
    ((3, 7, 14), (3, 10, 30)),
    ((7, 28, 56), (7, 28, 56)),
)
PROTECTION = ((0, 0), (95, 7), (90, 7), (99, 7), (95, 5), (95, 10))
SLOW = (17, 30, 41, 42)
ONCE = (16, 40, 45)
STANDARD = (6.0, -5.0, 1.5, 3.0, 3, 2, -1.0)
CAPS = (0.0, 2.0, 3.0)
VOLUME = (1.5, 1.2, 2.0)
MA = (5, 3, 7)


def buy_blocks():
    """原全部买卖表作为前缀，补充的条件只在消费该参数的买点启用。"""
    base, _ = design.grid("strategy")
    yield np.column_stack([base, np.broadcast_to(STANDARD, (len(base), len(STANDARD)))])
    extra = []
    for cutoff in (5.0, 7.0):
        extra.append((13, (cutoff, *STANDARD[1:])))
    for k, down, up in product((18, 19), (-5.0, -3.0, -7.0), (1.5, 0.0, 3.0)):
        if (down, up) != STANDARD[1:3]:
            extra.append((k, (6.0, down, up, *STANDARD[3:])))
    for px, (recent, n) in product((3.0, 2.0, 5.0), ((3, 2), (5, 2), (5, 3))):
        if (px, recent, n) != STANDARD[3:6]:
            extra.append((28, (*STANDARD[:3], px, recent, n, -1.0)))
    for gate, opts in extra:
        yield np.asarray(
            [
                (pool, gate, rank, lo, hi, gap, 0, *design.STOCK0, *opts)
                for pool, rank, lo, hi, gap in product(
                    design.POOLS, range(4), design.LOW, design.HIGH, design.GAP
                )
            ],
            float,
        )
    for limit, fallback in product((9.5, 4.0, 3.0), CAPS):
        if fallback >= limit:
            continue
        yield np.asarray(
            [
                (
                    pool,
                    10,
                    rank,
                    lo,
                    hi,
                    limit,
                    0,
                    *design.STOCK0,
                    *STANDARD[:-1],
                    fallback,
                )
                for pool, rank, lo, hi in product(
                    design.POOLS, range(4), design.LOW, design.HIGH
                )
            ],
            float,
        )


def arguments(x, block):
    """按子网格只调整可见的决策条件。高开检查发生在选定当日第一名之后。"""
    args = list(x.buy_args)
    b = block[0]
    gate = int(b[1])
    opts = tuple(b[len(design.BUY_COLS) :])
    if opts == STANDARD:
        return tuple(args)
    require(
        np.all(block[:, 1] == gate)
        and np.all(block[:, len(design.BUY_COLS) :] == opts),
        "混入其他买点",
    )
    threshold, lo, hi, px, period, count, fallback = opts
    t, j = x.signals.T
    p = x.a.p
    sig = x.flags[:, 0]
    args[4] = args[4].copy()
    args[5] = args[5].copy()
    if gate == 13:
        args[4][0, gate] = (args[1] > threshold) | (
            (sig & (policy.SEAL | policy.STRONG)) != 0
        )
    elif gate in (18, 19):
        rel = p.mark[t + 1, j] / p.mark[t, j]
        ok = (rel >= 1.0 + lo / 100.0 - 1e-10) & (rel <= 1.0 + hi / 100.0 + 1e-10)
        args[5][:, gate] = np.where(ok, args[5][:, 15 if gate == 18 else 16], -99999)
    elif gate == 28:
        d = t[:, None] - np.arange(int(period))[None, :]
        tick = p.close[d, j[:, None]]
        limited = (tick <= p.floor[d, j[:, None]] + 1e-8) & p.bounded[d, j[:, None]]
        args[4][0, gate] = (limited.sum(axis=1) < count) & (p.close[t, j] >= px)
    elif gate == 10:
        # 动态上限统一覆盖原 10 号和带 9.5% 信号上限的 26 号。
        supported = (sig & (policy.SEAL | policy.STRONG)) != 0
        args[4][0, gate] = True
        args[5][:, gate] = np.where(supported, int(b[5] * 100), int(fallback * 100))
        args[6] = args[6].copy()
        args[6][args[6][:, 0] >= args[5][:, gate], 0] = 99999.0
    else:
        raise ValueError("不认识的增量策略")
    return tuple(args)


def direct_args(x, b):
    """独立逐日账户按原始报价和条件上限执行，避免将第二名当递补。"""
    xx = copy(x)
    args = list(arguments(x, b[None, :]))
    buy = b.copy()
    if b[-1] >= 0:
        k = int(b[1])
        buy[6] = 1
        args[4][1, k] = (args[1] > b[3]) & (args[1] <= b[4])
        args[6] = x.buy_args[6]
    xx.buy_args = tuple(args)
    return xx, buy


def entry_sets(x, blocks):
    def inputs():
        for block in blocks:
            args = arguments(x, block)
            for i in range(0, len(block), 8192):
                yield events.paths(block[i : i + 8192], args, x.a.begin)

    return kernel.unique_rows(inputs())


def trailing(k):
    return 8 if k == 30 else (6 if k in SLOW else (k - 19 if k in (20, 21, 22) else 0))


def standard_sell(s):
    return (*s, 1.5, 5, 0, trailing(s[0]), 5)


def expanded():
    base = list(map(standard_sell, design.sells()))
    yield from base
    original = set(base)
    for k in design.SELLS:
        if k in (20, 21, 22):
            # 原来 20/21/22 固定持有一、二、三天，另计四至八天的固定期限。
            if k == 22:
                for h in range(4, 9):
                    yield (k, 5, 4, 0, 0, 0, 1.5, 5, 0, h, 5)
            continue
        ordinary = (
            ((1.5, 5, 0),)
            if k in (19, 39)
            else tuple(product(VOLUME, MA, range(len(TRENDS))))
        )
        tp_sl = [(0, 0)] if k != 23 else []
        if k in (19, 23):
            tp_sl.extend(product((5, 8, 12), (3, 5, 7)))
        extend = (5, 6, 8) if k in SLOW else (0,)
        defer = (3, 5, 7) if k in SLOW + ONCE else (5,)
        for tr, h, pr, (tp, sl), ordinary_spec, e, defer_loss in product(
            design.TRAIL,
            design.HOLD,
            range(len(PROTECTION)),
            tp_sl,
            ordinary,
            extend,
            defer,
        ):
            s = (k, tr, h, pr, tp, sl, *ordinary_spec, e, defer_loss)
            if s not in original:
                yield s


def masks(x):
    """个股与分类分别按信号锁定的股票、行业或概念索引。"""
    p, a = x.a.p, x.a
    t, j = x.signals.T
    k = x.df.k.to_numpy(dtype=np.int32)
    steps = np.arange(1, x.ordinary.shape[1] + 1)
    d = np.minimum(t[:, None] + steps, a.stop - 1)
    cols = j[:, None]
    amt = (
        pd.DataFrame(p.amount)
        .rolling(5, min_periods=1)
        .mean()
        .shift(1)
        .to_numpy()[d, cols]
    )
    dump = p.pct[d, cols] < 0
    volume = p.amount[d, cols]
    v = np.stack([dump & (volume > amt * ratio) for ratio in VOLUME]).astype(np.int8)
    m = (
        np.stack(
            [
                p.adj[d, cols]
                < pd.DataFrame(p.adj)
                .rolling(n, min_periods=3)
                .mean()
                .shift(1)
                .to_numpy()[d, cols]
                - 1e-12
                for n in MA
            ]
        ).astype(np.int8)
        * 2
    )
    sec = (
        np.load(OUT / "industry_close.npy").T
        if x.mode == "online"
        else np.load(OUT / "concept_close.npy")
    )
    trend = np.stack(
        [
            4 * events.lost(p.adj, own)[d, cols].astype(np.int8)
            + 8 * events.lost(sec, industry)[d, k[:, None]].astype(np.int8)
            for own, industry in TRENDS
        ]
    )
    require(np.array_equal(v[0] + m[0] + trend[0], x.ordinary), "普通卖点未对齐")
    score = pd.read_csv(OUT / "market_days.csv").score.to_numpy()
    lag = np.zeros(len(p.days))
    lag[a.begin + 1 : a.stop] = score[:-1]
    protect = [np.zeros(len(p.days), bool)]
    for cut, win in PROTECTION[1:]:
        protect.append((lag > cut) & (p.index >= rolling(p.index[:, None], win)[:, 0]))
    require(np.array_equal(protect[1], a.protect), "情绪保护未对齐")
    return v, m, trend, np.stack(protect)


def encoded(specs):
    code = np.asarray(specs, dtype=np.int32)
    code[:, 6] = [VOLUME.index(v) for v in specs[:, 6]]
    code[:, 7] = [MA.index(v) for v in specs[:, 7]]
    return code


@njit(cache=True)
def trigger(s, mask, peak, px, age, profit, protected, sig, bear, used):
    k, tr, h, pr, tp, sl = s[:6]
    if k in (20, 21, 22):
        return (6 if age >= s[9] else 0), used
    safe = protected and pr > 0
    give = peak > 0 and px <= peak * (1 - tr / 100) + 1e-12 and not safe
    expire = age >= h and not safe
    if k in (16, 17, 30, 40, 41, 42, 45):
        if give:
            return 2, used
        z = 0 if safe else mask
        minimum = -s[10] / 100.0
        if k in (17, 30, 41, 42):
            alive = (
                (k == 17 and bool(sig & (policy.SEAL | policy.STRONG)))
                or (k == 30 and profit > 0 and bool(sig & policy.SEAL))
                or (k == 41 and bool(sig & policy.CONFIRMED))
                or (k == 42 and bool(sig & policy.STRONG))
            )
            if used or z or expire:
                if alive and not profit < minimum and age < s[9]:
                    return 0, True
                if used:
                    return 5, True
        if expire:
            return 3, used
        if k in (16, 40, 45) and z and not used:
            hold = (
                (k == 16 and bool(sig & (policy.SEAL | policy.STRONG)))
                or (k == 40 and bool(sig & policy.SPREAD))
                or (k == 45 and bool(sig & policy.SEAL))
            )
            if hold and profit > minimum:
                return 0, True
        if z:
            return 1, used
        if sig & policy.BITS[k]:
            return 4, used
        return 0, used
    reason, used = policy.sell_now(
        0 if k == 23 else k, mask, give, expire, sig, safe, age, profit, bear, used
    )
    if (
        not reason
        and tp > 0
        and (profit >= tp / 100 - 1e-10 or profit <= -sl / 100 + 1e-10)
    ):
        reason = 4
    return reason, used


@njit(cache=True)
def exit_date(
    s, eid, signals, v, m, trend, flags, protection, adj, op, bear, offer, stop
):
    i, lag = eid // 3, eid % 3
    t, j = signals[i]
    entry = t + 1 + lag
    peak = 0.0
    used = False
    for u in range(1 + lag, min(stop - t, flags.shape[1])):
        day = t + u
        px = adj[day, j]
        if np.isfinite(px):
            peak = max(peak, px)
        mask = v[s[6], i, u - 1] + m[s[7], i, u - 1] + trend[s[8], i, u - 1]
        reason, used = trigger(
            s,
            mask,
            peak,
            px,
            u - lag,
            px / op[entry, j] - 1,
            protection[s[3], day],
            flags[i, u],
            bear[day, j],
            used,
        )
        if reason:
            return offer[day + 1, j] if day + 1 < stop else stop
    return -1 if t + flags.shape[1] < stop else stop


@njit(cache=True, parallel=True)
def block_dates(sells, eids, args):
    dates = np.empty((len(sells), len(eids)), np.int16)
    for i in prange(len(sells)):
        for h in range(len(eids)):
            dates[i, h] = exit_date(sells[i], eids[h], *args)
    return dates


def exits(x, encoded_sells, eids, parts):
    v, m, trend, protect = parts
    a, p = x.a, x.a.p
    args = (
        x.signals,
        v,
        m,
        trend,
        x.flags,
        protect,
        p.adj,
        p.aopen,
        p.close < p.open,
        a.sell,
        a.stop,
    )

    def blocks():
        for pos in range(0, len(encoded_sells), 2048):
            d = block_dates(encoded_sells[pos : pos + 2048], eids, args)
            require(d.min() >= 0, "扩展规则观察期越界")
            yield d

    return kernel.unique_rows(blocks())


def trace(x, b, s, parts):
    v, m, trend, protect = parts
    xx, buy = direct_args(x, b)
    xx.a = copy(x.a)
    xx.a.protect = protect[s[3]]
    xx.ordinary = v[s[6]] + m[s[7]] + trend[s[8]]
    return audit.trace(xx, buy, s, exit_rule=trigger.py_func)
