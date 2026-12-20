"""小参数组、共同错单与独立错单的快速复核。压力时保持日账，不从历史收益里扣一个常数。"""

from __future__ import annotations

from math import log

import numpy as np
from numba import njit, prange

from research.duo_v4_20261220 import portfolio as po
from research.duo_v4_20261220 import rotation as rt

from . import design as d
from . import engine as e

FIELDS = "score gain dd win n sharpe vol multi worst_year top1 top3".split()


@njit(cache=True)
def measure(x, y, targets, dates):
    # 宁可单独重新按日合账，保证同一证券在两侧卖出日不同也只记一笔。
    result = rt.evaluate(x, y, targets, dates // 100)
    g, m = po.assemble(x, y, targets, True)
    n = len(x)
    shares = np.zeros(n)
    active = np.zeros(n, np.int32)
    buy1 = buy2 = -1
    anchor = prev = 1.0
    year_min = 1.0e10
    for i in range(n):
        if x[i, 7]:
            buy1 = i
            active[i] += 1
        if y[i, 7]:
            buy2 = i
            active[i] += 1
        nav = g[i, 0]
        diff = nav - prev
        ratio = log(nav / prev) / diff if diff else 1.0 / prev
        if buy1 >= 0:
            shares[buy1] += ratio * g[i, 13] * (x[i, 0] - x[i - 1, 0])
            if x[i, 3]:
                active[buy1] -= 1
                buy1 = -1
        if buy2 >= 0:
            shares[buy2] += ratio * g[i, 14] * (y[i, 0] - y[i - 1, 0])
            if y[i, 3]:
                active[buy2] -= 1
                buy2 = -1
        if i + 1 == n or dates[i + 1] // 10000 != dates[i] // 10000:
            year_min = min(year_min, nav / anchor - 1.0)
            anchor = nav
        prev = nav
    values = np.zeros(3)
    idx = np.full(3, -1, np.int32)
    for i in range(n):
        if active[i] or shares[i] <= 0.0:
            continue
        for j in range(3):
            if shares[i] > values[j]:
                for k in range(2, j, -1):
                    idx[k] = idx[k - 1]
                    values[k] = values[k - 1]
                values[j] = shares[i]
                idx[j] = i
                break
    den = log(prev)
    out = np.empty(11)
    for i in range(8):
        out[i] = result[i]
    out[8] = year_min
    out[9] = values[0] / den if den > 1.0e-10 else 1.0
    out[10] = np.sum(values) / den if den > 1.0e-10 else 1.0
    return out, idx


@njit(cache=True, parallel=True)
def many(t, book, keys, weights, lo, mode, lag, left, right, tr):
    n = len(t.day)
    m = max(len(keys), len(left), len(right))
    stats = np.empty((m, 11))
    top = np.empty((m, 3), np.int32)
    for j in prange(m):
        i = np.int64(j)
        a, b, k = keys[i if len(keys) > 1 else 0]
        lmask = left[i if len(left) > 1 else 0]
        rmask = right[i if len(right) > 1 else 0]
        x, y = e.linked(
            t,
            book[a : a + 1],
            book[b : b + 1],
            np.zeros(1, np.int32),
            lo,
            n,
            mode,
            lag,
            lmask,
            rmask,
            tr,
        )
        v, w = measure(x, y, weights[k, lo:n], t.day[lo:n])
        stats[i] = v
        top[i] = w
    return stats, top


def packs(t, pairs):
    arms = {}
    weights = {}
    ids = []
    for p in pairs:
        a, b = (arms.setdefault(arm, len(arms)) for arm in (p.left, p.right))
        k = weights.setdefault((p.middle, p.shift, p.span), len(weights))
        ids.append([a, b, k])
    from .fast import factors

    return (
        np.array(list(arms), float),
        np.array(ids, np.int32),
        np.ascontiguousarray(factors(t, tuple(weights)).T),
    )


def evaluate(t, lo, job, tr, mode="matched", event=None):
    if event is None:
        event = e.blank(t)
    if not isinstance(event, tuple):
        event = (event, event)
    masks = [q[None, :, :] if q.ndim == 2 else q for q in event]
    m = max(len(job[1]), len(masks[0]), len(masks[1]))
    assert all(len(v) in (m, 1) for v in [job[1], *masks]) and all(
        v.shape[1:] == (len(t.day), 4) for v in masks
    )
    return many(t, *job, lo, *d.scene(mode), *masks, tr)
