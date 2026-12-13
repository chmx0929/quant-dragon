"""截止当日完整收盘的入场、市场过滤和排序。数值比较用小数，成交额用原始千元。"""

from __future__ import annotations

import pickle

import numpy as np
import pandas as pd
from numba import njit

from .common import AGE, DATA, ENTRY, RANK, ROLE


def lag(a, n):
    result = np.full(a.shape, np.nan)
    result[n:] = a[:-n]
    return result


def rolling(a, n, op="mean"):
    return (
        getattr(pd.DataFrame(a).rolling(n, min_periods=n), op)()
        .to_numpy()
        .copy(order="C")
    )


def prepare(p):
    """跨日收益取同一股票两日原价和各日因子。均线、突破和排序要求完整报价。"""
    close = p.adj
    p.ma5 = rolling(close, 5)
    ma20 = rolling(close, 20)
    p.r5 = close / lag(close, 5) - 1
    p.r20 = close / lag(close, 20) - 1
    r1 = close / lag(close, 1) - 1
    ratio = p.amount / lag(rolling(p.amount, 20), 1)
    vola = rolling(r1, 20, "std")
    high = p.high * p.factor
    prev_high20 = lag(rolling(high, 20, "max"), 1)
    # 年高观察需上市覆盖前250个交易日。停牌日无最高价，不用零填充。
    hi250 = lag(pd.DataFrame(high).rolling(250, min_periods=220).max().to_numpy(), 1)
    hi250[np.arange(len(close))[:, None] - p.listed < 250] = np.nan
    location = close / hi250
    tiny = np.abs(p.r5) <= 0.03 + 1e-12
    green = p.close > p.open
    width = p.high - p.low
    flags = [
        np.ones_like(p.valid),
        close > prev_high20 + 1e-10,
        p.r5 >= 0.08 - 1e-12,
        (close >= ma20 - 1e-10) & (close < p.ma5 - 1e-10) & (p.r20 > 1e-12),
        (close >= p.ma5 - 1e-10) & (lag(close, 1) < lag(p.ma5, 1) - 1e-10),
        p.r5 <= -0.08 + 1e-12,
        r1 <= -0.05 + 1e-12,
        (lag(p.r5, 1) <= -0.06 + 1e-12) & green & (r1 > 1e-12),
        None,
        None,
        location <= 0.5 + 1e-12,
        location <= 1 / 3 + 1e-12,
        tiny & (ratio < 0.70 - 1e-12),
        (ratio >= 1.5 - 1e-12)
        & (width > 0)
        & (4 * (p.close - p.low) >= 3 * width - 1e-10)
        & green,
    ]
    if len(flags) != len(ENTRY):
        raise ValueError("入场字典未对齐")
    p.flags = np.zeros(close.shape, dtype=np.uint16)
    for k, f in enumerate(flags):
        if f is not None:
            p.flags[f] |= np.uint16(1 << k)
    # 小值优先。无有效排序值时置于所有有效值后，同分按证券代码。
    p.scores = np.stack((-p.amount, -p.r5, p.r5, vola, -p.r20, -ratio))
    p.scores[~np.isfinite(p.scores)] = np.inf
    np.round(p.scores[1:], 12, out=p.scores[1:])
    with (DATA / "index/sse_daily.pkl").open("rb") as f:
        sse = pickle.load(f)
    index = pd.Series(
        [sse.get(d, {}).get("close", np.nan) for d in p.days], dtype=float
    )
    available = p.valid & np.isfinite(p.close) & np.isfinite(p.pre_close)
    breadth = (available & (p.close > p.pre_close)).sum(axis=1) / np.maximum(
        1, available.sum(axis=1)
    )
    p.breadth = breadth
    p.sse = index.to_numpy()
    p.gates = np.array(
        [
            np.ones(len(close), bool),
            index >= index.rolling(20).mean() - 1e-10,
            breadth <= 0.25,
            breadth <= 0.40,
        ]
    )
    if not np.isfinite(p.sse[p.days >= "20220104"]).all():
        raise ValueError("上证基准缺日")


def masks(p, rows, indices):
    d, j, g = rows[:, 0], rows[:, 1], rows[:, 2]
    flag = p.flags[d, j].copy()
    ret3 = indices / lag(indices, 3) - 1
    ret5 = indices / lag(indices, 5) - 1
    # 板块中途有断档时不计算跨段涨幅。
    continuous = np.isfinite(rolling(indices, 6))[d, g]
    restart = (
        continuous
        & (ret3[d, g] >= 0.03 - 1e-12)
        & (indices[d, g] > lag(rolling(indices, 5, "max"), 1)[d, g] + 1e-12)
    )
    resilient = continuous & (ret5[d, g] < -1e-12) & (p.r5[d, j] >= 0.02 - 1e-12)
    flag[restart] |= 1 << 8
    flag[resilient] |= 1 << 9
    bits = rows[:, 5]
    roles = (
        1
        | (bits << 1)
        | (((bits & 3) > 0).astype(int) << 5)
        | (((bits & 12) > 0).astype(int) << 6)
    )
    roles |= ((bits & (bits - 1)) != 0).astype(int) << 7
    roles |= rows[:, 6] << 8
    ages = np.zeros(len(rows), np.uint8)
    for k, (a, b) in enumerate(AGE):
        ages[(rows[:, 4] >= a) & (rows[:, 4] <= b)] |= 1 << k
    return flag, roles.astype(np.uint16), ages


@njit(cache=True)
def _offsets(t, role, age, entry, days, nrole, nage, nentry):
    nkey = nrole * nage * nentry
    spans = np.zeros((nkey, days + 1), np.int32)
    for i in range(len(t)):
        for r in range(nrole):
            if not (role[i] >> r) & 1:
                continue
            for a in range(nage):
                if not (age[i] >> a) & 1:
                    continue
                key = (r * nage + a) * nentry
                for e in range(nentry):
                    if (entry[i] >> e) & 1:
                        spans[key + e, t[i] + 1] += 1
    pos = 0
    for key in range(nkey):
        for d in range(days + 1):
            pos += spans[key, d]
            spans[key, d] = pos
    return spans, pos


@njit(cache=True)
def _expand(ids, t, role, age, entry, spans, nrole, nage, nentry, n):
    out = np.empty(n, np.int32)
    ptr = spans.copy()
    for i in ids:
        for r in range(nrole):
            if not (role[i] >> r) & 1:
                continue
            for a in range(nage):
                if not (age[i] >> a) & 1:
                    continue
                key = (r * nage + a) * nentry
                for e in range(nentry):
                    if (entry[i] >> e) & 1:
                        k = key + e
                        x = ptr[k, t[i]]
                        out[x] = i
                        ptr[k, t[i]] = x + 1
    return out


def books(p, rec, indices, ev):
    """位掩码展开，一次按日期和各排序键编排。每个组合仍独立逐日下单。"""
    rows = rec[rec[:, 3] == ev]
    d, j, g = rows[:, 0], rows[:, 1], rows[:, 2]
    entry, role, age = masks(p, rows, indices)
    shape = len(ROLE), len(AGE), len(ENTRY)
    spans, n = _offsets(d, role, age, entry, len(p.days), *shape)
    if n >= 2**31:
        raise OverflowError("候选行过多")
    sorted_idx = np.empty((len(RANK), n), np.int32)
    for k in range(len(RANK)):
        # 股票在多个主题时先取较新记录，最后按组序。后续不允许换组挤入同题。
        ids = np.lexsort((g, rows[:, 4], j, p.scores[k, d, j], d))
        sorted_idx[k] = _expand(ids, d, role, age, entry, spans, *shape, n)
    return rows, spans, sorted_idx
