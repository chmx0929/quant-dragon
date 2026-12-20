"""按计划、成交、收盘和次日委托的顺序运行。分批回款和完整平仓使用不同字段。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit

from research.duo_v4_20261220 import portfolio as po
from research.multi_v4_20261220 import engine as base

from . import design as d

# 0..20 与旧合账兼容。11 只在清仓日记录该笔历次回款合计，用于两侧判胜。
# 21 是今日回款；22 已卖原单位份额，23 剩余，24 买入信号行号+1。
# 25..27 是分批成交价，28..30 当晚的各批触发原因，31..33 分批卖限。
# 34..35 是买限和成交价，36 是实际买入日，37 到期提价掩码，38 收盘至今最高价。
WHY = (
    "none",
    "expiry",
    "break_draw",
    "stop",
    "profit",
    "breakeven",
    "trail",
    "time",
    "trim_up",
    "trim_down",
    "red",
    "stall",
    "drift",
    "mean",
    "opportunity_loss",
    "opportunity_fade",
    "risk",
    "activity",
    "any_close",
    "both_close",
)
WIDTH = 39


def blank(t):
    # 买入拒绝、卖出拒绝、首批/余仓/逐批首日故障、信号晚的领涨持有日偏移
    return np.zeros((len(t.day), 4), np.int32)


@njit(cache=True)
def decide(p, age, leg, calm, price, prior, top, cost, tr, change):
    """当晚收盘后才可用。第一返回值针对所有未触发份额，第二返回值表示能否按到期提价。"""
    life = int(p[4]) if leg else max(1, int(p[3]) + change)
    active = p[20] == 1 or p[20] == leg * 2
    mature = age >= life
    better = mature and calm and p[7] > 0
    if leg and p[5] and price <= top * (1.0 - p[5] * 0.01 + 1.0e-11):
        return 2, better
    if active:
        unit = (tr if p[12] else 1.0) * 0.01
        if unit > 0:
            if p[8] and price <= cost * (1.0 - unit * p[8] + 1.0e-11):
                return 3, False
            if p[9] and price >= cost * (1.0 + unit * p[9] - 1.0e-11):
                return 4, False
            if top >= cost * (1.0 + unit * p[10] - 1.0e-11):
                if p[19] == 3 and price <= cost * (1.0 + 1.0e-11):
                    return 5, False
                if p[11] and price <= top * (1.0 - unit * p[11] + 1.0e-11):
                    return 6, False
        red = price <= prior * (1.0 + 1.0e-11)
        if p[19] == 1 and mature and not red and age < life + 2:
            mature = False
        if p[19] == 2 and not mature and age == life - 1 and red:
            return 10, False
    if mature:
        return 1, better
    return 0, False


@njit(cache=True)
def clock(t, p, i, s, c, price, cost, high, tr):
    n = int(p[25])
    method = int(p[23])
    if method == 4:
        return t.code[i] >= 0 and price <= cost * (1.0 + 1.0e-11)
    if method == 5:
        return t.code[i] >= 0 and price < high * (1.0 - 1.0e-11)
    if method == 6:
        return t.skip[i] or not t.calm[i]
    if method == 7:
        if tr <= 0:
            return False
        spent = 0.0
        last = cost
        for k in range(s + 1, i + 1):
            mark = t.bars[k, c, 8]
            spent += abs(mark / last - 1.0)
            last = mark
        return spent >= n * tr * 0.01 - 1.0e-11
    if i - s < n:
        return False
    if method == 1:
        prior = cost
        for k in range(s + 1, i - n + 1):
            prior = max(prior, t.bars[k, c, 8])
        return high <= prior * (1.0 + 1.0e-11)
    if method == 2:
        return price <= (cost if i - s == n else t.bars[i - n, c, 8]) * (1.0 + 1.0e-11)
    mean = 0.0
    for k in range(i - n, i):
        mean += cost if k == s else t.bars[k, c, 8]
    return price <= mean / n * (1.0 + 1.0e-11)


@njit(cache=True)
def dual_exit(t, p, j, age, i, c, price, high):
    """信号份额与转弱份额独立。两者可能同日发生，也可能按相反顺序触发。"""
    start, k = int(p[24]), int(p[25])
    opportunity = age >= start and t.code[i] >= 0 and price < high * (1.0 - 1.0e-11)
    fade = age > start and age > k and price <= t.bars[i - k, c, 8] * (1.0 + 1.0e-11)
    if p[23] == 8:
        if j == 0 and opportunity:
            return 15
        if j == 2 and fade:
            return 12
    elif p[23] == 9 and (fade or opportunity):
        return 18
    elif p[23] == 10 and fade and opportunity:
        return 19
    return 0


@njit(cache=True)
def trim(p, j, age, price, cost, tr):
    unit = (tr if p[12] else 1.0) * 0.01
    target = p[15] if j == 0 else p[21]
    timer = p[14] if j == 0 else p[18]
    if unit > 0:
        if j == 0 and p[16] and price <= cost * (1.0 - unit * p[16] + 1.0e-11):
            return 9
        if target and price >= cost * (1.0 + unit * target - 1.0e-11):
            return 8
    return 7 if timer and age >= timer else 0


@njit(cache=True)
def track(t, book, index, lo, end, mode, lag, shock, atr, blocked):
    """每一批绑定独立首次申报日。已触发不会撤回，不因另一批到期而改变价格或重新计时。"""
    y = np.zeros((end - lo, WIDTH))
    hist = np.ones((2, 12))
    cnt = np.zeros(2, np.int32)
    slots = np.zeros(3)
    due = np.full(3, -1, np.int32)
    improve = np.zeros(3, np.bool_)
    cash = peak = prev = 1.0
    pending = stock = -1
    money = quantity = cost = high = total = 0.0
    posts = 0
    for i in range(lo, end):
        date = t.day[i]
        r = y[i - lo]
        if pending >= 0:
            s = pending
            leg = t.leg[s]
            p = book[index[s if len(index) > 1 else 0]]
            c = t.code[s]
            row = t.bars[i, c]
            fail = (len(shock) and (shock[i, 0] == -1 or shock[i, 0] == c + 1)) or (
                mode == 14 and posts % 5 == 0
            )
            bid, px = base.fill(
                row, t.depth[i, c], date, mode, True, int(p[1 + leg]), bool(fail)
            )
            pending = -1
            r[34], r[35] = bid, px
            if px > 0:
                r[7] = 1.0
                r[10] = money * px / bid
                cash -= r[10]
                high = cost = 0.01 * px * row[7]
                quantity = r[10] / cost
                total = 0.0
                stock = s
                enable = p[20] == 1 or p[20] == leg * 2
                slots[0] = 0.01 * p[13] if enable else 0.0
                slots[1] = 0.01 * p[17] if enable else 0.0
                slots[2] = 1.0 - slots[0] - slots[1]
                for j in range(3):
                    due[j] = -1
                    improve[j] = False
        value = 0.0
        if stock >= 0:
            s = stock
            p = book[index[s if len(index) > 1 else 0]]
            c = t.code[s]
            leg = t.leg[s]
            row = t.bars[i, c]
            r[24] = s + 1
            r[36] = t.day[s + 1]
            age = i - s
            remaining = 0.0
            trimmed_before = slots[0] + slots[1] + slots[2] < 1.0 - 1.0e-10
            for j in range(3):
                if slots[j] <= 0:
                    continue
                if due[j] >= 0 and i >= due[j] + lag:
                    bp = int(p[6]) if improve[j] and i - due[j] < p[7] else -1
                    fail = False
                    if len(shock):
                        defect = shock[i, 2]
                        early = j < 2 and (due[2] < 0 or due[j] < due[2])
                        end_batch = j == 2
                        last_due = due[j] == due[2]
                        if leg == 0 and p[23] == 8:
                            # 两份可反序。另一份若已卖，仍保留它的应卖日用于归因。
                            other_due = due[2 - j]
                            early = other_due < 0 or due[j] < other_due
                            end_batch = last_due = not early
                        fail = (
                            shock[i, 1] == -1
                            or shock[i, 1] == c + 1
                            or (
                                i == due[j] + lag
                                and (
                                    defect == 3
                                    or (defect == 1 and early)
                                    or (defect == 2 and end_batch and trimmed_before)
                                    # 仅供归因。4/5 分支故障，6/7 最后一批的整笔或余仓，
                                    # 8/9 指领涨在第 2/6 日收盘触发的卖单首次申报失败。
                                    or (defect == 4 and leg == 0)
                                    or (defect == 5 and leg == 1)
                                    or (
                                        defect == 6
                                        and leg == 0
                                        and last_due
                                        and not trimmed_before
                                    )
                                    or (
                                        defect == 7
                                        and leg == 0
                                        and last_due
                                        and trimmed_before
                                    )
                                    or (defect == 8 and leg == 0 and due[j] - s == 3)
                                    or (defect == 9 and leg == 0 and due[j] - s == 7)
                                )
                            )
                        )
                    quote, px = base.fill(
                        row, t.depth[i, c], date, mode, False, bp, fail
                    )
                    r[31 + j], r[25 + j] = quote, px
                    if px > 0:
                        r[22] += slots[j]
                        r[21] += slots[j] * quantity * (0.01 * px * row[7])
                        slots[j] = 0.0
                    else:
                        r[8] = 1.0
                remaining += slots[j]
            cash += r[21]
            total += r[21]
            r[23] = remaining
            if remaining <= 0:
                ratio = total / (quantity * cost)
                r[3] = 1.0
                r[4] = int(ratio > 1.0 + 1.0e-11)
                r[11] = total
                hist[leg, cnt[leg] % 12] = ratio
                cnt[leg] += 1
                stock = -1
            else:
                price = row[8]
                high = max(high, price)
                value = quantity * remaining * price
                r[5] = 1.0
                r[17] = quantity * remaining * (price - cost)
                r[20] = int(c == t.code[i])
                r[38] = high
                change = shock[s, 3] if len(shock) else 0
                why, better = decide(
                    p,
                    age,
                    leg,
                    t.calm[i],
                    price,
                    t.bars[i - 1, c, 8],
                    high,
                    cost,
                    atr[s],
                    change if abs(change) < 100 else 0,
                )
                if (
                    not why
                    and not leg
                    and 0 < p[23] < 8
                    and age >= p[24]
                    and clock(t, p, i, s, c, price, cost, high, atr[s])
                ):
                    why = 10 + int(p[23])
                    better = p[26] > 0 and t.calm[i] and p[7] > 0
                for j in range(3):
                    if slots[j] <= 0 or due[j] >= 0:
                        continue
                    trigger = (
                        why if why or j == 2 else trim(p, j, age, price, cost, atr[s])
                    )
                    dual = not leg and p[23] >= 8 and not why
                    if dual:
                        trigger = dual_exit(t, p, j, age, i, c, price, high)
                    if trigger:
                        due[j] = i + 1 + int(not leg and change == 100 + age)
                        improve[j] = (
                            better
                            if why
                            else (trigger == 7 and p[22] > 0 and t.calm[i] and p[7] > 0)
                        )
                        if dual:
                            improve[j] = p[26] > 0 and t.calm[i] and p[7] > 0
                        if improve[j]:
                            r[37] += 1 << j
                        r[14] = 1.0
                        r[28 + j] = trigger
        nav = cash + value
        peak = max(peak, nav)
        r[0], r[1], r[2] = nav, cash, 1.0 - nav / peak
        r[16] = value / nav
        r[19] = nav / prev - 1.0
        prev = nav
        if t.code[i] >= 0:
            p = book[index[i if len(index) > 1 else 0]]
            factor = t.budget[0, int(p[0]), i]
            if factor > 0:
                if stock >= 0:
                    r[15] = 2.0
                elif len(blocked) and blocked[i]:
                    r[15] = 3.0
                else:
                    leg = t.leg[i]
                    adj = 0.5
                    if cnt[leg] >= 12:
                        comp = 1.0
                        for h in range(12):
                            comp *= hist[leg, (cnt[leg] + h) % 12]
                        if comp < 1.0 - 1.0e-11:
                            adj = 0.25
                    money = min(cash, nav * 0.625, nav * (adj * factor))
                    if money / nav >= 0.05 - 1.0e-12:
                        pending = i
                        r[6] = 1.0
                        r[9] = money / nav
                        r[15] = 1.0
                        posts += 1
                    else:
                        r[15] = 5.0
    return y


@njit(cache=True)
def linked(t, left, right, index, lo, end, mode, lag, a, b, atr):
    no = np.zeros(end, np.bool_)
    nx, ny = no.copy(), no.copy()
    x = track(t, left, index, lo, end, mode, lag, a, atr, nx)
    y = track(t, right, index, lo, end, mode, lag, b, atr, ny)
    # 同股只由当晚持仓拦截，明日是否卖出不可见。若相互影响，按首个冲突日依次重放。
    for i in range(end - lo):
        if x[i, 6] and y[i, 20]:
            nx[i + lo] = True
            x = track(t, left, index, lo, end, mode, lag, a, atr, nx)
        elif y[i, 6] and x[i, 20]:
            ny[i + lo] = True
            y = track(t, right, index, lo, end, mode, lag, b, atr, ny)
    return x, y


def combine(days, x, y, w, reset=True):
    z, m = po.assemble(x, y, w, reset)
    z[:, 3] = z[:, 13] * x[:, 21] + z[:, 14] * y[:, 21]
    g = pd.DataFrame(z, columns=po.DAYS, index=pd.Index(days, name="day"))
    side = np.where((g.held == 0) & (g.orders > 0) & reset, w, g.left_fraction)
    g["reserved"] = side * x[:, 9] + (1.0 - side) * y[:, 9]
    g["trims"] = sum((v[:, 22] > 0) & (v[:, 5] > 0) for v in (x, y))
    g["blocked"] = sum(v[:, 15] == 3 for v in (x, y))
    g["orders_held"] = sum(v[:, 15] == 2 for v in (x, y))
    return g, m


def validate(g, x, y):
    cash = g.cash.shift(fill_value=1)
    assert np.all(g.held == (g.bought - g.sold).cumsum()) and g.held.max() <= 2
    assert np.all(g.sold <= g.held.shift(fill_value=0))
    assert (g.won <= g.sold).all() and (g.cash >= -1.0e-10).all()
    assert np.all(g.used <= cash + 1.0e-10) and (g.nav > 0).all()
    assert np.all(g.reserved * g.nav <= g.cash + 1.0e-10)
    assert np.all(g.used <= (g.reserved * g.nav).shift(fill_value=0) + 1.0e-10)
    np.testing.assert_allclose(
        g.cash, cash - g.used + g.release, atol=1.0e-10, rtol=1.0e-11
    )
    for v in (x, y):
        np.testing.assert_allclose(
            v[:, 23], np.cumsum(v[:, 7] - v[:, 22]), atol=1.0e-10
        )
        np.testing.assert_allclose(
            v[:, 1], 1.0 + np.cumsum(v[:, 21] - v[:, 10]), atol=1.0e-10, rtol=1.0e-11
        )
        assert not np.any((v[:, 7] > 0) & (v[:, 21] > 0))
        assert not np.any((v[:, 6] > 0) & (v[:, 5] > 0))
        assert np.all(v[:, 22] <= 1.0 + 1.0e-11)
    assert not np.any(x[:, 6] * y[:, 20] + y[:, 6] * x[:, 20])


def view(
    t,
    pair,
    origin=d.b.G,
    mode="matched",
    events=None,
    *,
    tr=None,
    reset=True,
    cut=0,
    verify=True,
):
    lo, hi = t.day.searchsorted([origin, cut or 20990101])
    left, right, index, w = d.clocks(t, pair)
    assert hi > lo and index[lo:hi].min() >= 0
    if events is None:
        events = blank(t)
    if not isinstance(events, tuple):
        events = (events, events)
    assert all(v.shape == (len(t.day), 4) for v in events)
    if tr is None:
        tr = d.atr(t)
    x, y = linked(t, left, right, index, lo, hi, *d.scene(mode), *events, tr)
    g, m = combine(t.day[lo:hi], x, y, w[lo:hi], reset)
    if verify:
        validate(g, x, y)
    return g, dict(zip(po.FIELDS, m, strict=True)), x, y
