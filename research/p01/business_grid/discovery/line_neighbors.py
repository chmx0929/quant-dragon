"""均线、市场、开盘和卖点参数的小幅改动，邻域分只读取选参期。"""

import re
import numpy as np
from numba import njit, prange
from . import shape_select_kernel as kernel
from ..settings import require

VALID = -1.0e7
INVALID = -1.0e8


def pack(adjacency):
    keys = sorted(adjacency)
    require(keys == list(range(len(keys))), "参数编号不连续")
    h = max(map(len, adjacency.values()))
    p = np.full((len(keys), h), -1, dtype=np.int32)
    for i, values in adjacency.items():
        require(i not in values and len(values) == len(set(values)), "重复相邻参数")
        p[i, : len(values)] = sorted(values)
    return p


def windows(entries):
    chart = {(r.low, r.high, r.skip, r.need): r.line for r in entries.itertuples()}
    edges = {}
    for key, i in chart.items():
        lo, hi, skip, need = key
        nearby = set()
        for k in (0, 1, 3):
            for step in (-1, 1):
                move = list(key)
                move[k] += step
                if tuple(move) in chart:
                    nearby.add(chart[tuple(move)])
        if lo == hi:
            for step in (-1, 1):
                move = (lo + step, hi + step, 0, 1)
                if move in chart:
                    nearby.add(chart[move])
        edges[i] = nearby
    return pack(edges)


def markets(frame):
    sets = {}
    for r in frame.itertuples():
        sets[r.market] = (r.study, r.hot, r.limit, r.delay)
    chart = {v: k for k, v in sets.items() if v[0] not in ("market", "base")}
    edges = {}
    for r in frame.itertuples():
        study, hot, count, delay = sets[r.market]
        found = re.fullmatch(r"情绪(\d+)涨停(\d+)", r.name)
        if found:
            hot, count = map(int, found.groups())
            study = "grid"
        if study == "base":
            study = "grid"
        key = (study, hot, count, delay)
        nearby = set()
        if study != "market":
            for k in (1, 2, 3):
                values = [
                    a for a in chart if all(a[q] == key[q] for q in range(4) if q != k)
                ]
                for step in (-1, 1):
                    candidates = [a for a in values if (a[k] - key[k]) * step > 0]
                    if candidates:
                        chosen = min(candidates, key=lambda a: abs(a[k] - key[k]))
                        nearby.add(chart[chosen])
        edges[r.market] = nearby
    return pack(edges)


def neighbors(key, windows, markets, exits):
    line, market, cap, sell = key
    alternatives = [
        (0, windows[line]),
        (1, markets[market]),
        (2, [cap - 1, cap + 1]),
        (3, exits[sell]),
    ]
    for axis, items in alternatives:
        for other in items:
            if other < 0 or (axis == 2 and other >= 5):
                continue
            case = list(key)
            case[axis] = int(other)
            yield tuple(case)


@njit(parallel=True, cache=True)
def normalized(data, years, out, part):
    for i in prange(len(data)):
        for j in range(data.shape[1]):
            v = data[i, j]
            first, value = kernel.read(v, years)
            if value <= VALID:
                out[i, j] = INVALID
            elif part == 0:
                out[i, j] = value
            elif out[i, j] > VALID:
                out[i, j] = 0.5 * (out[i, j] + value)


@njit(cache=True, inline="always")
def value(mem, prev, other, new, line, g, c, k, late):
    a = mem[prev[line, g, c], k]
    if late:
        b = other[new[line, g, c], k]
        if b <= VALID or a <= VALID:
            return INVALID
        return 0.5 * (a + b)
    return a


@njit(cache=True, parallel=True)
def pick(mem, prev, other, new, window, market, sales, family, nfamily, late, lo, hi):
    # 结果维度分别为均线、退出族、普通/邻域、全市场/除情绪阈值网格
    nmarket = prev.shape[1]
    size = prev.shape[2]
    n = len(family)
    coords = np.full((hi - lo, nfamily, 2, 2), -1, np.int32)
    score = np.full(coords.shape, INVALID)
    for line in prange(lo, hi):
        i = np.int64(line)
        near_l = np.empty(2 + window.shape[1] + market.shape[1], np.int32)
        near_g = np.empty_like(near_l)
        near_c = np.empty_like(near_l)
        for g in range(nmarket):
            for c in range(size):
                num = 0
                for a in window[i]:
                    if a >= 0:
                        near_l[num] = a
                        near_g[num] = g
                        near_c[num] = c
                        num += 1
                for b in market[g]:
                    if b >= 0:
                        near_l[num] = i
                        near_g[num] = b
                        near_c[num] = c
                        num += 1
                for t in (-1, 1):
                    if c + t >= 0 and c + t < size:
                        near_l[num] = i
                        near_g[num] = g
                        near_c[num] = c + t
                        num += 1
                for k in range(n):
                    center = value(mem, prev, other, new, i, g, c, k, late)
                    if center <= VALID:
                        continue
                    total = ss = 0.0
                    for r in sales[k]:
                        s = max(-10.0, value(mem, prev, other, new, i, g, c, r, late))
                        s -= center
                        total += s
                        ss += s * s
                    for a in range(num):
                        s = max(
                            -10.0,
                            value(
                                mem,
                                prev,
                                other,
                                new,
                                near_l[a],
                                near_g[a],
                                near_c[a],
                                k,
                                late,
                            ),
                        )
                        s -= center
                        total += s
                        ss += s * s
                    count = num + sales.shape[1]
                    mean = total / count
                    deviation = np.sqrt(max(0.0, ss / count - mean * mean))
                    adj = center + 0.5 * (mean - deviation)
                    j = family[k]
                    loc = (g * size + c) * n + k
                    for scope in range(2 if g < 28 else 1):
                        if center > score[i - lo, j, 0, scope]:
                            coords[i - lo, j, 0, scope] = loc
                            score[i - lo, j, 0, scope] = center
                        if adj > score[i - lo, j, 1, scope]:
                            coords[i - lo, j, 1, scope] = loc
                            score[i - lo, j, 1, scope] = adj
    return coords, score
