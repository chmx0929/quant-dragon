"""压缩单侧轨迹。总分用完整日数及每个真实月末，现金空闲期只略去零变化。"""

from __future__ import annotations

from hashlib import sha256
from math import log, sqrt
from typing import NamedTuple

import numpy as np
from numba import njit, prange

from research.duo_v4_20261220.kernel import assess, pnl_ok

from . import design as d
from . import engine as e

COLUMNS = "score gain dd sharpe n win".split()


@njit(cache=True, parallel=True)
def records(t, book, lo, mode, lag, event, tr):
    n = len(t.day) - lo
    out = np.empty((len(book), n, 7))
    block = np.empty(0, np.bool_)
    for j in prange(len(book)):
        x = e.track(
            t,
            book,
            np.array([j], np.int32),
            lo,
            len(t.day),
            mode,
            lag,
            event,
            tr,
            block,
        )
        entry = 0
        base = 1.0
        amount = 0.0
        for i in range(n):
            if x[i, 7]:
                entry = i + 1
                base = x[i - 1, 0]
                amount = x[i, 10]
            out[j, i, 3] = x[i, 7]
            out[j, i, 4] = entry if x[i, 3] else 0.0
            out[j, i, 5] = amount / base if x[i, 3] else 0.0
            out[j, i, 6] = (x[i, 11] - amount) / base if x[i, 3] else 0.0
            if x[i, 3]:
                entry = 0
            out[j, i, 0] = x[i, 0]
            out[j, i, 1] = entry
            out[j, i, 2] = x[i, 20]
    return out


class Batch(NamedTuple):
    raw: np.ndarray
    ids: np.ndarray
    months: np.ndarray
    weights: np.ndarray
    days: int


def factors(t, choices):
    hist = {}
    out = []
    for a, delta, *options in choices:
        span = options[0] if options else 4
        if span not in hist:
            hist[span] = d.history(t, span)
        out.append((a + delta * hist[span]) / 100.0)
    return np.ascontiguousarray(np.array(out).T)


def batch(t, book, lo, mode, event, tr, choices=d.WEIGHTS):
    raw = records(t, book, lo, *d.scene(mode), event, tr)
    conflict = raw[:, 1:, 3].any(axis=0) & raw[:, :-1, 2].any(axis=0)
    if conflict.any():
        raise RuntimeError(("已有同股，禁止解耦", t.day[lo + 1 :][conflict].tolist()))
    living = raw[:, :, 1].any(axis=0) | raw[:, :, 4].any(axis=0)
    assert not living[0] and living.any()
    pos = lo + np.flatnonzero(living)
    rows = np.ascontiguousarray(raw[:, living, :])
    del raw
    result = []
    by = {}
    ids = []
    for i, x in enumerate(rows):
        k = sha256(x).digest()
        if k not in by:
            by[k] = len(result)
            result.append(i)
        else:
            assert np.array_equal(rows[result[by[k]]], x)
        ids.append(by[k])
    # 资金分配由信号晚决定，空仓等待的再分配不产生盈亏，首笔成交时只取前一晚目标。
    return Batch(
        rows[result],
        np.array(ids, np.int32),
        t.day[pos] // 100,
        factors(t, choices)[pos - 1],
        len(t.day) - lo,
    )


@njit(cache=True)
def score(x, y, ym, weights, n, out):
    """同买同股两边的盈亏等到双方都清仓才合并，先平的一侧可另买其他股票。"""
    size = weights.shape[1]
    frame = 0
    left = right = 1.0
    old_a = old_b = 0
    closed = single_win = 0
    paired = 0
    c1 = c2 = p1 = p2 = 0.0
    wins = np.zeros(size)
    cash = np.ones(size)
    nav = np.ones(size)
    peak = np.ones(size)
    dd = np.zeros(size)
    mu = np.zeros(size)
    sq = np.zeros(size)
    neg = np.zeros(size)
    start = np.ones(size)
    best = np.ones(size)
    second = np.ones(size)
    month = ym[0]
    for i in range(len(x)):
        if ym[i] != month:
            month = ym[i]
            for k in range(size):
                v = nav[k] / start[k]
                start[k] = nav[k]
                if v > best[k]:
                    second[k] = best[k]
                    best[k] = v
                elif v > second[k]:
                    second[k] = v
        a = int(x[i, 1])
        b = int(y[i, 1])
        if not old_a and not old_b:
            if not a and not b:
                continue
            frame = i
            left = 1.0 if i == 0 else x[i - 1, 0]
            right = 1.0 if i == 0 else y[i - 1, 0]
            for k in range(size):
                cash[k] = nav[k]
        if x[i, 3] and y[i, 3]:
            paired = a
        if x[i, 4]:
            if int(x[i, 4]) == paired:
                c1, p1 = x[i, 5], x[i, 6]
            else:
                single_win += pnl_ok(x[i, 6], x[i, 5])
                closed += 1
        if y[i, 4]:
            if int(y[i, 4]) == paired:
                c2, p2 = y[i, 5], y[i, 6]
            else:
                single_win += pnl_ok(y[i, 6], y[i, 5])
                closed += 1
        if c1 > 0 and c2 > 0:
            # 同夜开两张单时必然两侧先空，最后一批清完前不能再复位。
            for k in range(size):
                w = weights[frame, k]
                wins[k] += pnl_ok(w * p1 + (1.0 - w) * p2, w * c1 + (1.0 - w) * c2)
            closed += 1
            paired = 0
            c1 = c2 = p1 = p2 = 0.0
        lval = x[i, 0] / left
        rval = y[i, 0] / right
        for k in range(size):
            w = weights[frame, k]
            value = cash[k] * (w * lval + (1.0 - w) * rval)
            r = value / nav[k] - 1.0
            peak[k] = max(peak[k], value)
            dd[k] = max(dd[k], 1.0 - value / peak[k])
            nav[k] = value
            mu[k] += r
            sq[k] += r * r
            neg[k] += min(0.0, r) ** 2
        old_a = a
        old_b = b
    for k in range(size):
        vol = sqrt(max(0.0, (sq[k] - mu[k] ** 2 / n) * 242 / max(n - 1, 1)))
        downside = sqrt(neg[k] * 242 / n)
        avg = mu[k] * 242 / n
        sr = avg / max(1.0e-12, vol)
        growth = log(nav[k]) * 242 / n
        trimmed = growth - log(best[k] * max(second[k], nav[k] / start[k])) * 242 / n
        total = single_win + wins[k]
        out[k, 0] = assess(
            sr,
            avg,
            downside,
            trimmed,
            vol,
            growth,
            dd[k],
            (total + 5.0) / (closed + 10.0),
        )
        out[k, 1] = nav[k] - 1.0
        out[k, 2] = dd[k]
        out[k, 3] = sr
        out[k, 4] = closed
        out[k, 5] = total / max(1, closed)


@njit(cache=True, parallel=True)
def cartesian(raw, months, weights, n, ii, jj):
    out = np.empty((len(ii), len(jj), weights.shape[1], 6))
    for i in prange(len(ii)):
        for j in range(len(jj)):
            score(raw[ii[i]], raw[jj[j]], months, weights, n, out[i, j])
    return out


def grid(z, left, right):
    li, ai = np.unique(z.ids[left], return_inverse=True)
    ri, bi = np.unique(z.ids[right], return_inverse=True)
    table = cartesian(z.raw, z.months, z.weights, z.days, li, ri)
    return table[ai[:, None], bi[None, :]]


@njit(cache=True, parallel=True)
def specific(raw, months, weights, n, pairs):
    out = np.empty((len(pairs), weights.shape[1], 6))
    for i in prange(len(pairs)):
        score(raw[pairs[i, 0]], raw[pairs[i, 1]], months, weights, n, out[i])
    return out


def singles(z):
    return specific(
        z.raw,
        z.months,
        np.ones((len(z.months), 1)),
        z.days,
        np.column_stack([z.ids, z.ids]),
    )[:, 0, :]
