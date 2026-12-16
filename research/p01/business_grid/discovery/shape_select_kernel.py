"""按买点形态、卖点族分块计算历史择优，所有比较在同一候选坐标内完成。"""

from functools import lru_cache

import numpy as np
import pandas as pd
from numba import njit, prange

from . import utility
from ..settings import require


def nearest(rules):
    labels, family = pd.factorize(rules.family, sort=False)
    keys = ["hold", "trail", "take", "stop", "protect", "atr10"]
    ranks = np.column_stack([pd.factorize(rules[k], sort=True)[0] for k in keys])
    flags = rules.signals.to_numpy(np.int64)
    output = []
    for i in range(len(labels)):
        same = np.flatnonzero(labels == labels[i])
        ids = same[same != i]
        dist = np.abs(ranks[ids] - ranks[i]).sum(axis=1) + np.array(
            [int(v ^ flags[i]).bit_count() for v in flags[ids]]
        )
        require(len(ids) >= 2, "退出族不足三种")
        output.append(ids[np.lexsort((ids, dist))[:2]])
    return labels, np.array(family), np.stack(output)


@lru_cache
def adjacent(width, markets, caps):
    coords = np.arange(width * markets * caps, dtype=np.int32).reshape(
        width, markets, caps
    )
    peers = np.full((coords.size, 4), -1, np.int32)
    for i, j, k in np.ndindex(coords.shape):
        options = [(i - 1, k), (i + 1, k), (i, k - 1), (i, k + 1)]
        for ii, (a, b) in enumerate(options):
            if a in range(width) and b in range(caps):
                peers[coords[i, j, k], ii] = coords[a, j, b]
    return peers


@njit(cache=True, inline="always")
def read(record, years):
    n = record["n"]
    w = record["w"]
    value = record["equity"]
    dd = record["dd"]
    scores = utility.scores(value, n, w, dd)
    if n <= 0 or value <= 0:
        return -1.0e8, -1.0e8
    normal = np.log2(value) / years + (w - 0.5 * n) * 10.0 / (n + 20.0) - 10.0 * dd
    return scores[0], normal


@njit(cache=True, inline="always")
def robust(x, b, k, peers, adj):
    n = 2
    a = max(-10.0, x[b, adj[k, 0]])
    c = max(-10.0, x[b, adj[k, 1]])
    total = a + c
    sq = a * a + c * c
    for other in peers[b]:
        if other >= 0:
            t = max(-10.0, x[other, k])
            total += t
            sq += t * t
            n += 1
    avg = total / n
    sigma = np.sqrt(max(0.0, sq / n - avg * avg))
    return 0.5 * (max(-10.0, x[b, k]) + avg - sigma)


@njit(cache=True, parallel=True)
def select(past, late, form, prev, recent, peers, adj, groups, nfamily):
    cut = prev.shape[1]
    m = prev.shape[0]
    out = np.full((m, nfamily, 7), -1, np.int64)
    ranks = np.full((m, nfamily, 7), -1e8)
    size = len(groups)
    for j in prange(m):
        x = np.empty((cut, size))
        y = np.empty((cut, size))
        for i in range(cut):
            a, b = prev[j, i], recent[j, i]
            for k in range(size):
                u, p = read(past[a, k], 5.0)
                v, tail = read(late[a, k], 2.0)
                w, c = read(form[b, k], 3.0)
                x[i, k] = 0.5 * (p + tail)
                y[i, k] = 0.5 * (x[i, k] + c)
                h = groups[k]
                for s, value in enumerate((u, v, w, x[i, k], y[i, k])):
                    if value > -1.0e7 and value > ranks[j, h, s]:
                        ranks[j, h, s] = value
                        out[j, h, s] = i * size + k
        for i in range(cut):
            for k in range(size):
                h = groups[k]
                if x[i, k] > -1.0e7:
                    z = robust(x, i, k, peers, adj)
                    if z > ranks[j, h, 5]:
                        ranks[j, h, 5] = z
                        out[j, h, 5] = i * size + k
                if y[i, k] > -1.0e7:
                    z = robust(y, i, k, peers, adj)
                    if z > ranks[j, h, 6]:
                        ranks[j, h, 6] = z
                        out[j, h, 6] = i * size + k
    return out, ranks


@njit(cache=True, parallel=True)
def overview(v, weight, lo, hi, target):
    size = v.shape[1]
    best = np.full((size, 4), -1, np.int64)
    maxima = np.full((size, 4), -1e8)
    counts = np.zeros((size, 9), np.int64)
    hist = np.zeros((size, 341), np.int64)
    for k in prange(size):
        for a in range(lo, hi):
            n = v[a, k]["n"]
            w = v[a, k]["w"]
            eq = v[a, k]["equity"]
            d = v[a, k]["dd"]
            mass = weight[a]
            counts[k, 0] += mass
            if n < 1:
                counts[k, 1] += mass
                continue
            if eq <= 0:
                counts[k, 2] += mass
                continue
            counts[k, 3] += mass
            s = utility.scores(eq, n, w, d)
            if s[0] > target[0]:
                counts[k, 4] += mass
            if eq > 1.0:
                counts[k, 5] += mass
            if w * 2 > n:
                counts[k, 6] += mass
            if s[0] > target[0] and n >= 30:
                counts[k, 7] += mass
            if (
                s[0] > target[0]
                and n >= 30
                and s[1] > target[1]
                and s[2] > target[2]
                and s[3] > target[3]
            ):
                counts[k, 8] += mass
            bucket = min(340, max(0, int(np.floor((s[0] + 20.0) * 10.0))))
            hist[k, bucket] += mass
            for j in range(4):
                if s[j] > maxima[k, j]:
                    best[k, j] = a
                    maxima[k, j] = s[j]
    return best, maxima, counts, hist
