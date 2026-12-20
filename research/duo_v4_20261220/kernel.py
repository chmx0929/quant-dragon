"""批量组合。两侧时钟独立，只有两侧全空才能按比例分配，所有金额都以总本金为分母。"""

from __future__ import annotations

from hashlib import sha256
from math import log, sqrt

import numpy as np
from numba import njit, prange

from research.multi_v4_20261220.engine import walk
from research.multi_v4_20261220.rules import SCENES


# 在静态账户中，另一侧唯一可影响实际成交的条件是前夜已有同股。
# pool() 先对整个集合做全覆盖检查，出现冲突即拒绝解耦，须改用真实联动重跑。
@njit(cache=True, parallel=True)
def records(t, book, lo, mode):
    n = len(t.day) - lo
    # 0 净值，1 收盘持仓对应的买日序号加一，2 持股当日又有同证券信号。
    # 3 发生买入，4 发生卖出，5/6 已卖出部分占买前本站净值的成本与盈亏。
    # 所有平仓信息均留在实际卖出日，不回写买入日。
    out = np.zeros((len(book), n, 7))
    blank = np.empty((0, 2), np.int32)
    for j in prange(len(book)):
        _, a = walk(t, book, np.array([j], np.int32), lo, len(t.day), mode, blank, 3)
        k = 0
        cash0 = 1.0
        amount = 0.0
        for i in range(n):
            if a[i, 7] > 0:
                k = i + 1
                cash0 = 1.0 if i == 0 else a[i - 1, 0]
                amount = a[i, 10]
                out[j, i, 3] = 1.0
            if a[i, 3] > 0:
                out[j, i, 4] = k
                out[j, i, 5] = amount / cash0
                out[j, i, 6] = (a[i, 11] - amount) / cash0
                k = 0
            out[j, i, 0] = a[i, 0]
            out[j, i, 1] = k
            out[j, i, 2] = a[i, 20]
    return out


def pool(t, book, lo, mode):
    assert np.all(book[:, 9] == 1) and np.all(book[:, 19] == 0)
    raw = records(t, book, lo, SCENES.index(mode))
    would_buy = raw[:, 1:, 3].any(axis=0)
    held_signal = raw[:, :-1, 2].any(axis=0)
    clash = would_buy & held_signal
    if np.any(clash):
        raise RuntimeError(("已有同股需逐笔联动", t.day[lo + 1 :][clash].tolist()))
    live = raw[:, :, 1].any(axis=0) | raw[:, :, 4].any(axis=0)
    # 只跳过对所有方案都没有持仓或交易的日期。波动仍用完整交易日数计算。
    active = np.ascontiguousarray(raw[:, live, :])
    assert np.all(np.isfinite(active)) and len(active[0]) > 0
    inv = {}
    take = []
    ids = []
    for j, row in enumerate(active):
        key = sha256(row).digest()
        if key not in inv:
            inv[key] = len(take)
            take.append(j)
        else:
            assert np.array_equal(row, active[take[inv[key]]])
        ids.append(inv[key])
    return (
        active[take],
        np.asarray(ids, np.int32),
        np.ascontiguousarray(t.day[lo:][live] // 100),
    )


@njit(cache=True, inline="always")
def pnl_ok(x, c):
    return int(x > 1e-11 * c)


@njit(cache=True, inline="always")
def assess(sr, r, b, g, v, h, d, p):
    return (
        0.50 * sr
        + 0.15 * r / (b + 0.04)
        + 0.2 * g / (v + 0.03)
        + 0.15 * h / (d + 0.05)
        + 0.30 * h
        + 1.5 * (p - 0.5)
        - d
    )


COLS = "score gain dd win n sharpe vol growth trimmed downside left_only right_only shared multi wins".split()


@njit(cache=True)
def summary(x, y, months, n, weights):
    # 资金复位只发生在双方空仓时；空仓期间净值不动，可以等价地将首次划转推到成交日。
    size = len(weights)
    left = right = 1.0
    k0 = k1 = 0
    distinct = ox = oy = both = 0
    closed = single_win = 0
    # 同日同证券开仓的两部分若分批卖，最长只会有一笔尚未完成的同日配对。
    pending = 0
    p_left = p_right = c_left = c_right = 0.0
    w0 = np.zeros(size)
    amount = np.ones(size)
    nav = np.ones(size)
    peak = np.ones(size)
    dd = np.zeros(size)
    mean = np.zeros(size)
    sq = np.zeros(size)
    neg = np.zeros(size)
    start_month = np.ones(size)
    top1 = np.ones(size)
    top2 = np.ones(size)
    month = months[0]
    for i in range(len(x)):
        if months[i] != month:
            month = months[i]
            for k in range(size):
                rel = nav[k] / start_month[k]
                start_month[k] = nav[k]
                if rel > top1[k]:
                    top2[k] = top1[k]
                    top1[k] = rel
                elif rel > top2[k]:
                    top2[k] = rel
        tx = int(x[i, 1])
        ty = int(y[i, 1])
        if not k0 and not k1:
            for k in range(size):
                amount[k] = nav[k]
            left = 1.0 if i == 0 else x[i - 1, 0]
            right = 1.0 if i == 0 else y[i - 1, 0]
        if tx and ty and tx != ty:
            distinct += 1
        if x[i, 3] and y[i, 3]:
            if pending != 0 or tx != ty:
                raise ValueError("跨账户同日标的不符")
            pending = tx
        sx = int(x[i, 4])
        sy = int(y[i, 4])
        if sx:
            if sx == pending:
                c_left = x[i, 5]
                p_left = x[i, 6]
            else:
                single_win += pnl_ok(x[i, 6], x[i, 5])
                ox += 1
                closed += 1
        if sy:
            if sy == pending:
                c_right = y[i, 5]
                p_right = y[i, 6]
            else:
                single_win += pnl_ok(y[i, 6], y[i, 5])
                oy += 1
                closed += 1
        if c_left > 0 and c_right > 0:
            # 同晚两张新单要求两边均空，主网格固定复位，成本按各自的买限成交率折算。
            for k in range(size):
                w = weights[k]
                w0[k] += pnl_ok(
                    p_left * w + p_right * (1 - w), c_left * w + c_right * (1 - w)
                )
            closed += 1
            both += 1
            pending = 0
            c_left = c_right = p_left = p_right = 0.0
        if k0 or k1 or tx or ty:
            first = x[i, 0] / left
            second = y[i, 0] / right
            for k in range(size):
                w = weights[k]
                today = amount[k] * (w * first + (1.0 - w) * second)
                r = today / nav[k] - 1.0
                peak[k] = max(peak[k], today)
                dd[k] = max(dd[k], 1.0 - today / peak[k])
                nav[k] = today
                mean[k] += r
                sq[k] += r * r
                neg[k] += min(r, 0.0) ** 2
        k0 = tx
        k1 = ty
    out = np.empty((size, 15))
    for k in range(size):
        v = sqrt(max(0, (sq[k] - mean[k] ** 2 / n) * 242 / max(1, n - 1)))
        b = sqrt(neg[k] * 242 / n)
        r = mean[k] * 242 / n
        sr = r / max(1e-12, v)
        h = log(nav[k]) * 242 / n
        two = top1[k] * max(top2[k], nav[k] / start_month[k])
        g = h - log(two) * 242 / n
        wins = w0[k] + single_win
        p = (wins + 5.0) / (closed + 10.0)
        z = assess(sr, r, b, g, v, h, dd[k], p)
        out[k, 0] = z
        out[k, 1] = nav[k] - 1
        out[k, 2] = dd[k]
        out[k, 3] = wins / max(1, closed)
        out[k, 4] = closed
        out[k, 5] = sr
        out[k, 6] = v
        out[k, 7] = h
        out[k, 8] = g
        out[k, 9] = b
        out[k, 10] = ox
        out[k, 11] = oy
        out[k, 12] = both
        out[k, 13] = distinct
        out[k, 14] = wins
    return out


@njit(cache=True, parallel=True)
def pairs(raw, month, n, weights):
    # 上三角算一次。反向只是对调子账户和资金占比。
    m = len(raw)
    size = len(weights)
    out = np.empty((m, m, size, 5))
    distinct = np.zeros((m, m), np.bool_)
    eligible = np.zeros((m, m), np.bool_)
    for i in prange(m):
        # 一短一长分散尾部耗时，避免第一批线程集中跑长行。
        a = i // 2 if i % 2 == 0 else m - 1 - i // 2
        for j in range(a, m):
            v = summary(raw[a], raw[j], month, n, weights)
            enough = v[0, 4] * 242 >= n * 8
            distinct[a, j] = distinct[j, a] = (
                min(v[0, 10], v[0, 11]) * 242 >= n and v[0, 13] * 242 >= 2 * n
            )
            eligible[a, j] = eligible[j, a] = enough
            for k in range(size):
                for h in range(5):
                    idx = 5 if h == 3 else (3 if h == 4 else h)
                    out[a, j, k, h] = v[k, idx]
                    if a != j:
                        out[j, a, size - 1 - k, h] = v[k, idx]
    return out, distinct, eligible
