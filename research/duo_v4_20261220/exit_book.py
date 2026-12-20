"""只支持一套账户持有一只证券。退出条件逐晚更新，卖出下限、现金和记录沿用原有单仓。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd
from numba import njit, prange

from research.multi_v4_20261220 import engine
from research.multi_v4_20261220.rules import SCENES

from . import basis as b
from . import portfolio as po

RISKS = ("W", "K", "G", "K15")
SALES = ("W", "K", "G")
SIGNALS = (
    "fixed",
    "red",
    "loss",
    "pull2",
    "pull4",
    "uncalm",
    "weakK",
    "two_down",
    "vote",
    "amplitude",
    "wait_green",
    "early_red",
)
DAYS = (4, 5, 6, 7, 8)
META = tuple(product(RISKS, SALES, SIGNALS, DAYS))


def grid(q):
    return np.array(
        [
            (*b.change(q[r], b.shape(q[s]._replace(life_l=m))), SIGNALS.index(g))
            for r, s, g, m in META
        ],
        float,
    )


def amplitude(t):
    """仅当日已有首名才计算。近十个交易日缺任一有效日则放弃振幅提前触发。"""
    z = np.full(len(t.day), 1.0)
    for i in np.flatnonzero(t.code >= 0):
        if i >= 9:
            v = t.bars[i - 9 : i + 1, t.code[i]]
            if (v[:, :5] > 0).all():
                z[i] = np.mean((v[:, 2] - v[:, 3]) / v[:, 0])
    return z


@njit(cache=True)
def close(t, style, s, age, c, mark, top, bought, limit, tr):
    if style == 0:
        return age >= limit
    if age < limit - 1:
        return False
    if age >= limit + 1:
        return True
    i = s + age
    down = mark <= t.bars[i - 1, c, 8] * (1.0 + 1.0e-11)
    losing = mark < bought * (1.0 - 1.0e-11)
    draw = 1.0 - mark / top
    if style == 1:
        return down
    if style == 2:
        return losing
    if style == 3:
        return draw >= 0.02 - 1.0e-11
    if style == 4:
        return draw >= 0.04 - 1.0e-11
    if style == 5:
        return not t.calm[i]
    if style == 6:
        return t.skip[i]
    if style == 7:
        return mark < t.bars[i - 2, c, 8] * (1.0 - 1.0e-11)
    if style == 8:
        return int(down) + int(losing) + int(draw >= 0.02 - 1.0e-11) >= 2
    if style == 9:
        return draw >= tr[s] - 1.0e-11
    if style == 10:
        return age >= limit and down
    if style == 11:
        return age >= limit or down
    raise ValueError("未知领涨触发")


@njit(cache=True)
def track(t, book, index, lo, end, mode, shock, tr):
    # 前一日晚的单笔冻结金额，独立原始权益和两类已实现收益历史。
    hist = np.ones((2, 12))
    cnt = np.zeros(2, np.int32)
    y = np.zeros((end - lo, 21))
    pending = stock = due = -1
    improvement = False
    money = quantity = basis = high = 0.0
    cash = last = peak = 1.0
    orders = 0
    for i in range(lo, end):
        d = t.day[i]
        r = y[i - lo]
        if pending >= 0:
            plan = pending
            p = book[index[plan]]
            leg = t.leg[plan]
            c = t.code[plan]
            bp = (50 if leg == 0 else 0) + int(p[leg])
            fail = (len(shock) > 0 and (shock[i, 0] == -1 or shock[i, 0] == c + 1)) or (
                mode == 14 and orders % 5 == 0
            )
            bar = t.bars[i, c]
            bid, px = engine.fill(bar, t.depth[i, c], d, mode, True, bp, fail)
            pending = -1
            if px > 0:
                r[7] = 1.0
                r[10] = money * px / bid
                cash -= r[10]
                high = basis = px * 0.01 * bar[7]
                quantity = r[10] / basis
                stock = plan
                due = -1
        value = 0.0
        if stock >= 0:
            p = book[index[stock]]
            c = t.code[stock]
            leg = t.leg[stock]
            bar = t.bars[i, c]
            if due >= 0 and i >= due + int(mode == 7 or mode == 14):
                bp = int(p[5]) if improvement and i - due < p[6] else -1
                fail = len(shock) > 0 and (shock[i, 1] == -1 or shock[i, 1] == c + 1)
                _, px = engine.fill(bar, t.depth[i, c], d, mode, False, bp, fail)
                if px > 0:
                    end_price = px * 0.01 * bar[7]
                    ratio = end_price / basis
                    r[3] = 1.0
                    r[4] = int(ratio > 1.0 + 1.0e-11)
                    r[11] = end_price * quantity
                    cash += r[11]
                    hist[leg, cnt[leg] % 12] = ratio
                    cnt[leg] += 1
                    stock = -1
                else:
                    r[8] = 1.0
            if stock >= 0:
                mark = bar[8]
                high = max(high, mark)
                value = quantity * mark
                r[5] = 1.0
                r[17] = quantity * (mark - basis)
                r[20] = int(c == t.code[i])
                age = i - stock
                if due < 0:
                    maturity = (
                        age >= int(p[3])
                        if leg
                        else close(
                            t,
                            int(p[22]),
                            stock,
                            age,
                            c,
                            mark,
                            high,
                            basis,
                            int(p[2]),
                            tr,
                        )
                    )
                    trail = (
                        leg
                        and p[4] > 0
                        and mark <= high * (1.0 - p[4] * 0.01 + 1.0e-11)
                    )
                    if maturity or trail:
                        due = i + 1
                        r[14] = 1.0
                        improvement = maturity and t.calm[i] and p[6] > 0
        nav = cash + value
        peak = max(peak, nav)
        r[0] = nav
        r[1] = cash
        r[2] = 1.0 - nav / peak
        r[16] = value / nav
        r[19] = nav / last - 1.0
        last = nav
        if t.code[i] >= 0:
            p = book[index[i]]
            factor = t.budget[int(p[7]), int(p[8]), i]
            if factor > 0:
                if stock >= 0:
                    r[15] = 2.0
                else:
                    leg = t.leg[i]
                    adj = 1.0
                    if cnt[leg] >= 12:
                        comp = 1.0
                        for h in range(12):
                            comp *= hist[leg, (cnt[leg] + h) % 12]
                        if comp < 1.0 - 1.0e-11:
                            adj = 0.5
                    money = min(cash, nav * p[11], nav * (p[10] * factor * adj))
                    if money / nav >= p[15] - 1.0e-12:
                        pending = i
                        r[6] = 1.0
                        r[9] = money / nav
                        r[15] = 1.0
                        orders += 1
                    else:
                        r[15] = 5.0
    return y


@njit(cache=True)
def linked(t, book, left_id, r, lo, end, mode, shock, tr):
    x = track(t, book, left_id, lo, end, mode, shock, tr)
    y = track(t, book, r, lo, end, mode, shock, tr)
    left = shock.copy()
    right = shock.copy()
    for i in range(end - lo - 1):
        if x[i, 6] and y[i, 20]:
            left[lo + i + 1, 0] = -1
            x = track(t, book, left_id, lo, end, mode, left, tr)
        if y[i, 6] and x[i, 20]:
            right[lo + i + 1, 0] = -1
            y = track(t, book, r, lo, end, mode, right, tr)
    return x, y


def parameters(t, series):
    dates = sorted(series)
    valid = np.searchsorted(dates, t.day, side="right") - 1
    values = np.array([series[d] for d in dates])[valid]
    return (
        values[:, 0].astype(np.int32),
        values[:, 1].astype(np.int32),
        np.ascontiguousarray(values[:, 2]),
    )


def view(t, book, series, tr, origin=b.G, mode="matched", event=None):
    s = t.day.searchsorted(origin)
    if event is None:
        event = np.zeros((len(t.day), 2), np.int8)
    assert min(series) <= t.day[s]
    left_id, r, w = parameters(t, series)
    x, y = linked(t, book, left_id, r, s, len(t.day), SCENES.index(mode), event, tr)
    data, z = po.assemble(x, y, w[s:], True)
    g = pd.DataFrame(data, columns=po.DAYS, index=pd.Index(t.day[s:], name="day"))
    f = np.where((g.held == 0) & (g.orders > 0), g.target, g.left_fraction)
    g["reserved"] = f * x[:, 9] + (1.0 - f) * y[:, 9]
    assert (g.held == (g.bought - g.sold).cumsum()).all() and (
        g.sold <= g.held.shift(fill_value=0)
    ).all()
    cash = g.cash.shift(fill_value=1)
    np.testing.assert_allclose(g.cash, cash - g.used + g.release, atol=1.0e-9)
    assert np.all(g.used <= cash + 1.0e-9) and g.cash.min() > -1.0e-10
    assert np.all(g.reserved * g.nav <= g.cash + 1.0e-9)
    assert np.all(g.used <= (g.reserved * g.nav).shift(fill_value=0) + 1.0e-9)
    return g, z, x, y


@njit(cache=True, parallel=True)
def pool(t, book, lo, mode, tr):
    n = len(t.day) - lo
    active = np.zeros((len(book), n, 7))
    shock = np.empty((0, 2), np.int8)
    for k in prange(len(book)):
        x = track(
            t, book, np.full(len(t.day), k, np.int32), lo, len(t.day), mode, shock, tr
        )
        entry = 0
        prev = 1.0
        amount = 0.0
        for i in range(n):
            if x[i, 7]:
                entry = i + 1
                prev = x[i - 1, 0]
                amount = x[i, 10]
                active[k, i, 3] = 1.0
            if x[i, 3]:
                active[k, i, 4] = entry
                active[k, i, 5] = amount / prev
                active[k, i, 6] = (x[i, 11] - amount) / prev
                entry = 0
            active[k, i, 0] = x[i, 0]
            active[k, i, 1] = entry
            active[k, i, 2] = x[i, 20]
    return active
