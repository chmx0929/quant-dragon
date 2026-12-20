"""无换股的收盘决策。不读取次日开盘、报价、买卖可行性或资金回款。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from numba import njit

from research.rotation_v4_20261220.decisions import strength as previous_strength

WHY = (
    "none",
    "expiry",
    "break_draw",
    "unused",
    "slow_trend",
    "slow_first",
    "end_market",
    "end_score",
    "stop",
    "end_cap",
    "slow_due",
    "protect",
    "end_grade",
    "end_combined",
)


def prepare(data):
    """市场新增四列由既有单边历史秩分合成。T 当晚的市况不写入 T 以前。"""
    if data.feed.m.shape[1] == 11:
        return data
    a = data.feed.m
    assert a.shape[1] == 7
    f = data.factors
    n = np.arange(len(a))
    total = a[:, 5].copy()
    total[1:] += a[:-1, 5]
    total[2:] += a[:-2, 5]
    avg = total / np.minimum(3, n + 1)
    medium = (f.marketTrend5 + f.marketTrend20 + f.marketRise5 - f.marketDrop20) / 4
    cool = (
        f.market_advance
        + f.market_breadth5
        - f.marketDrop5
        - f.market_broken
        - f.marketVol5
    ) / 5
    m = np.column_stack([a, avg, (a[:, 1] + a[:, 6]) / 2, medium, cool])
    assert np.isfinite(m).all() and np.max(abs(m)) <= 1 + 1e-10
    return replace(data, feed=data.feed._replace(m=m))


@njit(cache=True)
def fraction(feed, w, i):
    """快侧的本金，只有两侧都空且要发单才调用。四舍六入五取偶，与原权重表相同。"""
    span, power, width, metric, method, center, base = w
    m = 100 * feed.m[i, metric] - base
    if span <= 20:
        active = 1.0 if feed.hist[i, span - 1] > 0 else 0.0
    elif span == 21:
        active = (
            int(feed.hist[i, 4] > 0)
            + int(feed.hist[i, 9] > 0)
            + int(feed.hist[i, 19] > 0)
        ) / 3.0
    else:
        active = 0.0
        for j in range(20):
            if feed.hist[i, j] > 0:
                active += 1.0
        active /= 20.0
    if method == 7:
        m = (m + 100 * feed.q[i, 3]) / 2
    if method == 8:
        m = (m - 100 * feed.q[i, 3]) / 2
    b = (
        min(1.0, max(0.0, 0.5 + m / (2.0 * width)))
        if width
        else (1.0 if m >= -1.0e-9 else 0.0)
    )
    value = 1.0 - 2.0 * active * b
    if method == 1:
        value = 1.0 - 2.0 * b
    elif method == 2:
        value = 1.0 - 2.0 * active
    elif method == 3:
        value = 1.0 - active - b
    elif method == 4:
        value = (1.0 - 2.0 * b) * active
    elif method == 5:
        value = 1.0 - 2.0 * active * (1.0 - b)
    elif method == 6:
        value = 1.0 - 2.0 * (1.0 - active) * b
    elif method == 9:
        value = (1.0 - 2.0 * b) if feed.t.leg[i] else (1.0 - 2.0 * active)
    # 先消掉半个百分点附近的浮点尾数，再按百分比取偶数。
    points = np.rint((center + power * value) * 1.0e9) / 1.0e9
    return 0.01 * min(95.0, max(5.0, np.rint(points)))


@njit(cache=True)
def candidate(feed, r, i):
    t = feed.t
    amount = t.budget[0, r[0], i] * r[25] * 0.01
    base = r[1 + t.leg[i]]
    gate = r[27]
    if not gate or not r[26]:
        return amount, base
    if gate == 1:
        weak = feed.m[i, 1] < 0
    elif gate == 2:
        weak = feed.m[i, 5] < 0
    elif gate == 3:
        weak = feed.q[i, 3] < 0
    elif gate == 4:
        weak = feed.q[i, 7] < 0
    elif gate == 5:
        weak = feed.hist[i, 9] > 0
    elif gate == 6:
        weak = not t.calm[i]
    else:
        weak = feed.atr[i] >= 4.0
    return amount, max(0, base + (r[26] if weak else 0))


@njit(cache=True)
def clip(x):
    return min(1.0, max(-1.0, x))


@njit(cache=True)
def strength(feed, k, i, s, c, cost, peak):
    if k <= 7:
        return previous_strength(feed, k, i, s, c, cost, peak)
    t = feed.t
    unit = max(0.01, 0.01 * feed.atr[s])
    today = t.bars[i, c, 8]
    low = max(s, i - 3)
    start = cost if low == s else t.bars[low, c, 8]
    change = clip((today / start - 1) / unit)
    fade = clip(1 + 2 * (today / peak - 1) / unit)
    pnl = clip((today / cost - 1) / unit)
    if k == 8:
        return 50 * (change + fade)
    rel = previous_strength(feed, 4, i, s, c, cost, peak) * 0.01
    if k == 9:
        return 100 * (rel + fade + pnl) / 3
    # 同价的复权乘除顺序可能差几个浮点尾数。先排除平盘噪声，再判涨跌方向和效率。
    path = 0.0
    move = 0.0
    pos = 0.0
    last = start
    for j in range(low + 1, i + 1):
        p = t.bars[j, c, 8]
        if abs(p - last) > 1.0e-11 * last:
            path += abs(p - last)
            move += p - last
            pos += 1 if p > last else -1
        last = p
    direction = move / max(path, 1e-12)
    breadth = pos / (i - low)
    if k == 10:
        return 50 * (direction + fade)
    if k == 11:
        return 100 * (breadth + fade + rel) / 3
    return 100 * (direction + breadth + pnl + fade) * 0.25


@njit(cache=True)
def renew(p, age, span, cap, h, m, first_limit):
    """答复是否允许再多一个交易日，以及分级时记录的期限。已触发的原卖单永不取消。"""
    elapsed = age - span
    style = p[8]
    a = h - p[11]
    b = m - p[12]
    step = p[14]
    if not style or cap == 0:
        return 1, 0
    if elapsed >= cap:
        return 9, first_limit
    if style in (3, 7, 9):
        if elapsed == 0:
            room = a if style == 3 else min(a, b)
            first_limit = (
                min(cap, 1 + int(np.floor((room + 1e-9) / max(1, step))))
                if room >= -1e-9 and b >= -1e-9
                else 0
            )
        if elapsed >= first_limit:
            return (12 if elapsed else (6 if b < -1e-9 else 7)), first_limit
        if style == 3:
            return 0, first_limit
        if style == 9:
            return (6 if b < -1e-9 else 0), first_limit
    if style == 4:
        if b < -30.0 - 1e-9:
            return 6, first_limit
        return (0 if a + 0.5 * b >= step * elapsed - 1e-9 else 13), first_limit
    if style == 5:
        b -= elapsed * step
    if style == 2:
        a -= elapsed * step
    if style == 6:
        a -= elapsed * step
        b -= elapsed * step * 0.5
    if style == 8 and elapsed:
        a += step
    if b < -1e-9:
        return 6, first_limit
    if a < -1e-9:
        return 7, first_limit
    return 0, first_limit


@njit(cache=True)
def action(feed, p, i, s, c, cost, high, prior, shift):
    t = feed.t
    leg = t.leg[s]
    age = i - s
    today = t.bars[i, c, 8]
    span = max(1, p[3 + leg] + shift)
    cap = p[28] if leg and p[28] >= 0 else p[13]
    if p[15] != 2 and p[15] != leg:
        cap = 0
    lift = t.calm[i] and p[6] > 0 and p[7] > 0
    h = strength(feed, p[9], i, s, c, cost, high)
    m = feed.m[i, p[10]] * 100
    why = 0
    extend = 0
    atr = feed.atr[s] * 0.0001
    if leg and p[5] > 0 and today <= high * (1 - 0.01 * p[5] + 1e-11):
        why = 2
        lift = lift and age >= span
    elif p[24] and atr > 0 and today <= cost * (1 - p[24] * atr + 1e-11):
        why = 8
        lift = False
    elif age >= span:
        why, prior = renew(p, age, span, cap, h, m, prior)
        extend = int(why == 0)
    if (
        not why
        and p[16]
        and atr > 0
        and m < p[18] - 1e-9
        and high >= cost * (1 + p[16] * atr - 1e-11)
        and today <= high * (1 - p[17] * atr + 1e-11)
    ):
        why = 11
        lift = False
        extend = 0
    a = b = why
    # 原慢侧有独立的首份条件。第二份达到基准期后若获准续持，改由续持条件管理。
    if not leg and p[19] and not why:
        red = today < high * (1 - 1e-11)
        if age >= p[20]:
            k = p[23]
            vs = cost if age == 1 else t.bars[i - 1, c, 8]
            ok = (
                (k == 1 and red and t.code[i] >= 0)
                or (k == 2 and red)
                or (k == 3 and today < vs * (1 - 1e-11))
                or k == 4
                or (k == 5 and m < -1e-9 and red)
                or (k == 6 and atr > 0 and today <= high * (1 - 50 * atr + 1e-11))
            )
            if ok:
                a = 5
        if age >= span:
            a = 10
        if (
            age < span
            and age >= p[21]
            and today <= t.bars[i - p[22], c, 8] * (1 + 1e-11)
        ):
            b = 4
    return a, b, lift, extend, h, m, prior
