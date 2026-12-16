"""次日成交、持有跟踪与离场。所有触发在收盘确认，绝不按当日触发价回填。"""

from itertools import product
from types import SimpleNamespace
import numpy as np
import pandas as pd
from numba import njit, prange
from .. import peers
from ..settings import require, SIDE
from . import actions, factors, labels, links

# 按位标记。个股、指数及同伴状态均只使用今晚已知的行情。
TRIGGERS = {
    0: "无额外触发",
    1: "锁定群走弱",
    2: "概念跌破5日",
    4: "个股跌破5日",
    8: "个股跌破10日",
    16: "市场急跌",
    32: "概念放缓",
    64: "放量下跌",
    128: "收阴",
    256: "同伴均值转负",
    512: "概念退潮",
    1024: "市场转弱",
    2048: "冲高回落",
}


def describe(bits):
    if not bits:
        return TRIGGERS[0]
    return "或".join(name for k, name in TRIGGERS.items() if bits & k)


def grid():
    specs = []

    def add(family, h, trail=0, tp=0, sl=0, signals=0, protect=0, atr=0):
        specs.append(
            dict(
                family=family,
                hold=h,
                trail=trail,
                take=tp,
                stop=sl,
                signals=signals,
                protect=protect,
                atr10=atr,
                reason=describe(signals),
            )
        )

    for h in (1, 2, 3, 4, 5, 7, 10, 15, 20, 30, 40):
        add("固定持有", h)
    for h, tr, bits, protection in product(
        (3, 4, 7, 12, 20), (3, 5, 7, 10), (0, 1, 3), (0, 1)
    ):
        add("回撤保护", h, tr, signals=bits, protect=protection)
    for h, tp, sl, bits in product((3, 5, 10, 20), (5, 8, 12, 20), (3, 5, 8), (0, 1)):
        add("止盈止损", h, tp=tp, sl=sl, signals=bits)
    for h, flag, sl in product(
        (4, 8, 15),
        (
            1,
            2,
            4,
            8,
            16,
            32,
            64,
            128,
            256,
            512,
            1024,
            2048,
            3,
            5,
            6,
            9,
            17,
            33,
            65,
            129,
            257,
            513,
            1025,
            2049,
        ),
        (0, 5),
    ):
        add("信号退出", h, sl=sl, signals=flag)
    for h, tr, mult, bits in product((5, 10, 20), (0, 7), (10, 15, 22, 30), (0, 3)):
        add("波动止损", h, tr, signals=bits, atr=mult)
    return pd.DataFrame(specs)


AXES = ["hold", "trail", "take", "stop", "signals", "protect", "atr10"]


def spec_array(g):
    return g[AXES].to_numpy(np.int32)


def arrays(a):
    p = a.p
    reg = peers.registry(p, a.waves)
    with np.errstate(invalid="ignore", divide="ignore"):
        f = np.zeros_like(p.valid, dtype=np.int32)
        for signal, k in ((4, 5), (8, 10)):
            f[p.adj < factors.roll(p.adj, k) - 1.0e-10] |= signal
        f[(p.pct < 0) & (p.amount > factors.roll(p.amount, 5) * 1.5)] |= 64
        f[p.close < p.open] |= 128
        f[(p.high / p.close - 1 > 0.045) & p.available] |= 2048
    m = a.market
    weak = np.zeros(len(p.days), np.int32)
    weak[m.t[(m.advance < 0.27) | (m.e1 < -2.0)].to_numpy()] |= 16
    weak[m.t[(m.e_ma5 < 0) & (m.advance < 0.44)].to_numpy()] |= 1024
    f |= weak[:, None]
    c = np.zeros_like(a.concept["ma5"], np.int32)
    c[a.concept["ma5"] < 0] |= 2
    c[a.concept["r1"] < -1.0] |= 32
    c[(a.concept["ma10"] < 0) & (a.concept["r3"] < -1.0)] |= 512
    safe = np.zeros(len(p.days), bool)
    ma = factors.roll(p.index, 7)[:, 0]
    safe[a.begin + 1 : a.stop] = (m.score.to_numpy()[:-1] > 95) & (
        p.index[a.begin + 1 : a.stop] >= ma[a.begin + 1 : a.stop]
    )
    atr = np.full_like(p.adj, np.nan, np.float32)
    for t, _ in links.blocks(p):
        ij = pd.read_parquet(
            links.DIR / f"links_{t}.parquet", columns=["t", "j"], use_threads=False
        )
        v = pd.read_parquet(
            links.DIR / f"stock_{t}.parquet", columns=["atr14"], use_threads=False
        )
        atr[ij.t, ij.j] = v.atr14.to_numpy()
    settled = actions.settle(p, labels.quotes(p))
    q = settled.quotes
    valid = p.available & p.bounded & np.isfinite(p.ret)
    state = (
        p.adj,
        settled.opening,
        settled.mark,
        p.ret,
        valid,
        reg.cols,
        reg.mask,
        reg.times,
        reg.invalid,
        atr,
        f,
        c,
        safe,
        q.offers,
        a.stop,
    )
    return SimpleNamespace(state=state, quotes=q, settled=settled)


@njit(cache=True)
def peers_at(t, j, w, ret, valid, cols, masks, times, invalid):
    if w < 0:
        return 0
    n = flex = fall = foll = down = 0
    total = v1 = v2 = 0.0
    for i in range(cols.shape[1]):
        other = cols[w, i]
        if other < 0:
            break
        if j == other or not valid[t, other] or invalid[t, other] >= times[w]:
            continue
        r = ret[t, other]
        n += 1
        total += r
        if masks[w, i] & 4:
            flex += 1
            v1 += r
            if r < -1e-10:
                fall += 1
        if masks[w, i] & 8:
            foll += 1
            v2 += r
            if r < -1e-10:
                down += 1
    out = 0
    if n >= 3 and total / n <= -0.01:
        out = 256
    if (flex >= 2 and fall >= 0.60 * flex and v1 / flex <= -0.01 + 1e-10) or (
        foll >= 2 and down >= 0.60 * foll and v2 / foll <= -0.01 + 1e-10
    ):
        out |= 1
    return out


@njit(cache=True)
def sequence(t, j, k, w, state, maximum):
    (
        close,
        opening,
        mark,
        ret,
        valid,
        cols,
        masks,
        times,
        invalid,
        atr,
        stock,
        concept,
        safe,
        offers,
        stop,
    ) = state
    enter = t + 1
    # 个股和同伴的出场信号用未来各日收盘逐日判定。延长只可能由情绪保护造成。
    last = min(enter + maximum, stop)
    while last < stop and safe[last - 1]:
        last += 1
    n = last - enter
    draw = np.empty(n, np.float64)
    profit = np.empty(n, np.float64)
    flags = np.empty(n, np.int32)
    peak = 0.0
    for u in range(n):
        d = enter + u
        px = close[d, j]
        if np.isfinite(px):
            peak = max(peak, px)
        draw[u] = 100 * (1 - px / peak) if peak > 0 else np.nan
        profit[u] = 100 * (px / opening[enter, j] - 1)
        flag = stock[d, j] | peers_at(d, j, w, ret, valid, cols, masks, times, invalid)
        if k >= 0:
            flag |= concept[d, k]
        flags[u] = flag
    return draw, profit, flags


@njit(cache=True)
def decide(rule, enter, draw, profit, flags, atr, safe):
    h, tr, tp, sl, bits, protect, atr10 = rule
    if atr10 > 0:
        vol = atr if np.isfinite(atr) else 4.0
        sl0 = min(18.0, max(2.0, atr10 * vol * 0.1))
    else:
        sl0 = sl * 1.0
    for i in range(len(draw)):
        if flags[i] & bits:
            return enter + i, 1
        if tp > 0 and profit[i] >= tp - 1.0e-10:
            return enter + i, 2
        if sl0 > 0 and profit[i] <= -sl0 + 1.0e-10:
            return enter + i, 3
        if not protect or not safe[enter + i]:
            if tr > 0 and draw[i] >= tr - 1.0e-10:
                return enter + i, 4
            if i + 1 >= h:
                return enter + i, 5
    return enter + len(draw), 0


@njit(cache=True, parallel=True)
def dates(events, specs, state):
    safe = state[12]
    atr = state[9]
    offers = state[13]
    stop = state[14]
    out = np.empty((len(events), len(specs)), np.int16)
    maximum = int(specs[:, 0].max())
    for i in prange(len(events)):
        t, j, k, w = events[i]
        draw, profit, flags = sequence(t, j, k, w, state, maximum)
        for s in range(len(specs)):
            d, _ = decide(specs[s], t + 1, draw, profit, flags, atr[t, j], safe)
            out[i, s] = offers[min(stop, d + 1), j]
    return out


@njit(cache=True)
def trade_values(event, sold, opening, mark, stop, side):
    t, j, k, w = event
    enter = t + 1
    units = side / opening[enter, j]
    low = high = final = 1.0
    dd = 0.0
    for d in range(enter, min(stop, sold + 1)):
        final = units * (opening[d, j] * side if d == sold else mark[d, j])
        if not np.isfinite(final) or final < 0 or (final == 0 and d != sold):
            raise ValueError("交易价格无效")
        low = min(low, final)
        high = max(high, final)
        dd = max(dd, 1 - final / high)
    return final, low, high, dd


@njit(cache=True)
def compact(events, leaves, opening, mark, stop, side):
    # 每笔相同离场日只存一条完整交易的高低回撤及终值。
    n = len(events)
    counts = np.full(stop + 1, -1, np.int32)
    size = 0
    for i in range(n):
        for d in leaves[i]:
            if counts[d] != i:
                size += 1
                counts[d] = i
    paths = np.empty((size, 4), np.float64)
    sale = np.empty(size, np.int16)
    ids = np.empty(leaves.shape, np.int32)
    counts[:] = -1
    start = 0
    for i in range(n):
        for k in range(leaves.shape[1]):
            d = leaves[i, k]
            if counts[d] < 0:
                sale[start] = d
                paths[start, :] = trade_values(events[i], d, opening, mark, stop, side)
                counts[d] = start
                start += 1
            ids[i, k] = counts[d]
        for d in leaves[i]:
            counts[d] = -1
    return paths, sale, ids


def trade_book(a, book, events, g, side=SIDE):
    specs = spec_array(g)
    require(len(events) > 0 and events[:, 0].max() < a.stop - 1, "信号日期越界")
    leave = dates(events, specs, book.state)
    require((leave >= events[:, 0:1] + 2).all(), "买入当天卖出")
    if a.p.delisted.any():
        # 不可退出时不能沿用退市前最后成交价形成虚假资产。
        invalid = a.p.delisted[a.stop - 1, events[:, 1]]
        require(not (leave[invalid] >= a.stop).any(), "含退市无法退出事件，须单列")
    paths, sale, ids = compact(
        events, leave, book.settled.opening, book.settled.mark, a.stop, side
    )
    require(np.array_equal(sale[ids], leave), "退出日等价压缩错误")
    return paths, sale, ids
