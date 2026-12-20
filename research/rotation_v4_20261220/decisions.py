"""收盘判断。没有次日开盘、参考价、成交估计或未来行情参数。"""

from __future__ import annotations

from numba import njit

WHY = (
    "none",
    "expiry",
    "break_draw",
    "old_atr",
    "old_price",
    "old_signal",
    "weak",
    "replace",
    "stop",
    "end_strong",
    "pressure",
    "protect",
)


# 8 固定现金补仓，9 仅已触发时换仓，两者从不改动原持仓的离场。
@njit(cache=True)
def fraction(feed, w, i):
    k = w[0]
    if k == 0:
        return 0.01 * w[1]
    active = feed.hist[i, w[3] - 1] > 0
    q = feed.q[i, 5]
    m = feed.m[i, 1]
    if k == 2:
        active = q >= 0
    if k == 3:
        active = m >= 0
    if k == 4:
        active = feed.q[i, 3] >= 0
    if k == 5:
        active = feed.t.leg[i] == 0
    if k == 6:
        active = active and q >= 0
    if k == 7:
        active = active or m < 0
    if k == 8:
        active = active and m >= 0
    if k == 9:
        active = q + m >= 0
    return 0.01 * (w[1] if active else w[2])


@njit(cache=True)
def candidate(feed, r, i):
    """只调用本侧门。包括质量的额外筛选、报价与预算倍率。"""
    t = feed.t
    leg = t.leg[i]
    bp = r[1 + leg]
    q = 100 * feed.q[i, r[10]]
    m = 100 * feed.m[i, r[11]]
    amt = t.budget[0, r[0], i] * r[28] * 0.01
    k = r[24]
    if (k == 1 or k == 3) and q < r[13] - 1e-9:
        amt = 0.0
    if (k == 2 or k == 3) and m < r[15] - 1e-9:
        amt = 0.0
    if k == 4 and (q < r[13] - 1e-9 or m < r[15] - 1e-9):
        amt *= 0.5
    if k == 5:
        bp += 25 if q < r[13] - 1e-9 else -15
    if k == 6:
        bp += 30 if m < r[15] - 1e-9 else -10
    if k == 7:
        bp += 40 if q + m < 0 else -20
    return amt, max(0, bp)


@njit(cache=True)
def clip(v):
    return max(-1.0, min(1.0, v))


@njit(cache=True)
def strength(feed, k, i, s, c, cost, high):
    """复权实际成本为第 0 步。持仓不足 3 日时相对强度和指数都从信号晚开始比较。"""
    t = feed.t
    mark = t.bars[i, c, 8]
    a = max(1.0, feed.atr[s]) * 0.01
    ref = cost if i == s + 1 else t.bars[i - 1, c, 8]
    first = max(s, i - 3)
    z = cost if first == s else t.bars[first, c, 8]
    ix = (
        feed.sse[i] / feed.sse[first] - 1
        if feed.sse[first] > 0 and feed.sse[i] > 0
        else 0.0
    )
    day = clip((mark / ref - 1) / a)
    pnl = clip((mark / cost - 1) / a)
    fade = clip(1.0 + 2.0 * (mark / high - 1) / a)
    drift = clip((mark / z - 1) / a)
    rel = clip((mark / z - 1 - ix) / a)
    if k == 1:
        return day * 100
    if k == 2:
        return pnl * 100
    if k == 3:
        return fade * 100
    if k == 4:
        return rel * 100
    if k == 5:
        return (pnl + fade + day + rel) * 25
    if k == 6:
        return (pnl + drift + rel) * (100 / 3.0)
    if k == 7:
        return (day + fade) * 50
    return 0.0


@njit(cache=True)
def flags(feed, r, i, s, c, cost, high, eligible):
    """只生成当前持仓的优先级，不检查明天的成交。"""
    style = r[8]
    h = strength(feed, r[9], i, s, c, cost, high)
    q = 100 * feed.q[i, r[10]]
    m = 100 * feed.m[i, r[11]]
    ready = i - s >= r[17]
    can = eligible and feed.t.code[i] != c
    lead = q - h
    inside = m >= r[15] - 1e-9
    good = q >= r[13] - 1e-9
    better = ready and can and good and inside and lead >= r[14] - 1e-9
    weak = ready and h <= r[12] + 1e-9
    strong = inside and h >= r[16] - 1e-9
    if style == 6:
        better = ready and can and good and lead + 0.5 * m >= r[14] - 1e-9
        weak = ready and h + 0.5 * m <= r[12] + 1e-9
        strong = h + 0.5 * m >= r[16] - 1e-9
    if style == 7:
        weak = ready and not inside and h <= 1e-9
        strong = inside and h >= r[16] - 1e-9 and not feed.t.skip[i]
    if style == 10:
        better = ready and can
    if style in (0, 2, 3):
        better = False
    if style not in (2, 5, 6, 7):
        weak = False
    if style not in (3, 4, 5, 6, 7, 11, 12, 13, 14, 15):
        strong = False
    return h, q, m, better, weak, strong


@njit(cache=True)
def action(feed, r, i, s, c, cost, high, eligible, change, used):
    """返回两个原始份额的决策原因和现金同步挂单许可。首次弱势可分批，余份保留到止损或最终到期。"""
    t = feed.t
    leg = t.leg[s]
    age = i - s
    price = t.bars[i, c, 8]
    normal = max(1, r[3 + leg] + change)
    active = r[22] == 1 or r[22] == 2 * leg
    style = r[8]
    h, q, m, better, weak, strong = flags(feed, r, i, s, c, cost, high, eligible)
    permit = active and better and r[20] > 0
    past = age >= normal
    lift = t.calm[i] and r[7] > 0
    why = 0
    bonus = False
    extend = 0
    if leg and r[5] > 0 and price <= high * (1 - r[5] * 0.01 + 1e-11):
        why = 2
        bonus = past and lift
    elif (
        active
        and r[27] > 0
        and feed.atr[s] > 0
        and price <= cost * (1 - r[27] * feed.atr[s] * 0.0001 + 1e-11)
    ):
        why = 8
    elif past:
        if active and age < normal + r[18] and strong and not better:
            extend = 1
        else:
            why = 1 if age == normal else 9
            bonus = lift
    a = why
    b = why
    if why == 0 and not leg and r[26]:
        # 旧 5/7 对照。上一轮的机会是两门并集，不追加质量条件。
        if (
            r[26] == 1
            and age >= 2
            and feed.atr[s] > 0
            and used >= feed.atr[s] * 0.01 - 1e-11
        ):
            a = b = 3
        elif r[26] == 2 and age >= 5 and price <= t.bars[i - 3, c, 8] * (1.0 + 1e-11):
            a = b = 4
        elif r[26] == 3:
            if age >= 4 and t.code[i] >= 0 and price < high * (1.0 - 1e-11):
                a = 5
            if age >= 5 and price <= t.bars[i - 3, c, 8] * (1.0 + 1e-11):
                b = 4
        bonus = lift
    elif why == 0 and active and style not in (8, 9) and (better or weak):
        a = 7 if better else 6
        # 第二道只有第一道通过后才生效。未通过时最多提前卖掉第一份，余份仍可独立触发。
        complete = r[19] == 100
        if style == 11:
            complete = h <= r[12] + 1e-9
        if style == 12:
            complete = q >= r[12] - 1e-9
        if style == 13:
            complete = q - h >= r[12] - 1e-9
        if style == 14:
            complete = m >= r[12] - 1e-9
        if style == 15:
            complete = q - h + 0.5 * m >= r[12] - 1e-9
        if complete or r[19] == 100:
            b = a
        bonus = lift and r[23] > 0
    if not why and active and r[30] and feed.atr[s] > 0 and (not r[33] or m < 0):
        unit = feed.atr[s] * 0.0001
        if high >= cost * (1 + unit * r[30] - 1e-11) and price <= high * (
            1 - unit * r[31] + 1e-11
        ):
            if not a:
                a = 11
            if r[32] and not b:
                b = 11
            if a == 11 and b in (0, 11):
                bonus = False
    return a, b, bonus, permit, extend, h, q, m
