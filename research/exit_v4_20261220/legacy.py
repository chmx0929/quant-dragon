"""旧原均衡含补充仓。沿用其独立开单逻辑，按同日同股实际成交金额重建合并胜负。"""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from research.duo_v4_20261220 import portfolio as po
from research.multi_v4_20261220 import engine as base

from . import design as d


@njit(cache=True)
def close_detail(t, plan, s, extra, mode, shock):
    code = t.code[s]
    leg = t.leg[s]
    bp, term, trail, lift, wait = base.terms(plan, leg, extra)
    row = t.bars[s + 1, code]
    _, price = base.fill(
        row,
        t.depth[s + 1, code],
        t.day[s + 1],
        mode,
        True,
        bp + (50 if not leg else 0),
        False,
    )
    peak = cost = price * 0.01 * row[7]
    due = -1
    improve = False
    for i in range(s + 1, len(t.day)):
        bar = t.bars[i, code]
        if due >= 0:
            if i < due + int(mode in (7, 14)):
                continue
            reject = shock[i, 1] == -1 or shock[i, 1] == code + 1
            adj = lift if improve and i - due < wait else -1
            _, px = base.fill(bar, t.depth[i, code], t.day[i], mode, False, adj, reject)
            if px > 0:
                return px * 0.01 * bar[7] / cost - 1.0, 1
        else:
            peak = max(peak, bar[8])
            expired = i - s >= term
            if expired or (
                trail > 0 and bar[8] <= peak * (1.0 - 0.01 * trail + 1.0e-11)
            ):
                due = i + 1
                improve = expired and t.calm[i] and wait > 0
    return 0.0, 0


@njit(cache=True)
def original(t, first, second, lo, mode, a, b):
    index = np.zeros(1, np.int32)
    x, y, _ = po.independent(t, first, index, second, index, lo, len(t.day), mode, a, b)
    lscale = rscale = 0.5
    closed = wins = 0.0
    prev = peak = 1.0
    mean = sq = gross = dd = 0.0
    n = len(x)
    for i in range(n):
        closed += x[i, 3] + y[i, 3]
        wins += x[i, 4] + y[i, 4]
        if x[i, 7] and y[i, 7]:
            # 仅事后汇总胜负。分别扣掉原分笔里的已平部分，双方都清仓才加合并结果。
            p, u = close_detail(t, first[0], lo + i - 1, x[i, 13] > 0, mode, a)
            q, v = close_detail(t, second[0], lo + i - 1, y[i, 13] > 0, mode, b)
            closed -= u + v
            wins -= int(p > 1.0e-11) + int(q > 1.0e-11)
            if u and v:
                cost_x = lscale * x[i, 10]
                cost_y = rscale * y[i, 10]
                closed += 1
                wins += int(cost_x * p + cost_y * q > (cost_x + cost_y) * 1.0e-11)
        value = lscale * x[i, 0] + rscale * y[i, 0]
        peak = max(peak, value)
        dd = max(dd, 1.0 - value / peak)
        r = value / prev - 1.0
        mean += r
        sq += r * r
        gross += 1.0 - (lscale * x[i, 1] + rscale * y[i, 1]) / value
        prev = value
        if not (x[i, 5] or y[i, 5]) and (x[i, 6] or y[i, 6]):
            lscale = 0.5 * value / x[i, 0]
            rscale = 0.5 * value / y[i, 0]
    vol = np.sqrt(max(0.0, (sq - mean**2 / n) * 242 / max(1, n - 1)))
    return (
        prev - 1.0,
        dd,
        wins / max(1.0, closed),
        closed,
        mean * 242 / n / max(vol, 1.0e-12),
        vol,
        gross / n,
    )


@njit(cache=True, parallel=True)
def many(t, first, second, lo, mode, aa, bb):
    n = len(aa)
    result = np.empty((n, 7))
    for i in prange(n):
        if len(second):
            result[i, :] = original(t, first, second, lo, mode, aa[i], bb[i])
        else:
            y = base.walk(
                t, first, np.zeros(1, np.int32), lo, len(t.day), mode, aa[i], 0
            )[0]
            for j, k in enumerate((1, 2, 3, 4, 6, 5, 8)):
                result[i, j] = y[k]
    return result


def batch(env, tag, lo, mode, left, right):
    first = env.q["S2" if tag == "Original" else tag]
    second = [env.q["K"]] if tag == "Original" else []
    return many(
        env.a.tape,
        np.array([first], float),
        np.array(second, float).reshape(-1, len(first)),
        lo,
        d.scene(mode)[0],
        left,
        right,
    )
