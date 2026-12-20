"""逐日按两套独立单仓的实际成交合账。规则切换只作用于新计划，资金复位只用当晚已知信息。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit

from research.multi_v4_20261220 import engine
from research.multi_v4_20261220.rules import SCENES

from . import basis as b

DAYS = "nav cash used release gross dd orders bought sold won delayed held added left_units right_units left_fraction left_orders right_orders both left_bought right_bought left_sale right_sale reset target".split()
FIELDS = "gain dd win n w vol sharpe mean_gross sortino multi max_gross worst".split()
DYNAMIC = ("inverse", "down", "minvar", "momentum")


@njit(cache=True)
def independent(t, bl, il, br, ir, lo, end, mode, lshock, rshock):
    """同股拦截只看前夜持仓。即使隔日有卖单也不能用另一账户加买同股。"""
    x = engine.walk(t, bl, il, lo, end, mode, lshock, 3)[1]
    y = engine.walk(t, br, ir, lo, end, mode, rshock, 3)[1]
    blocks = 0
    for j in range(end - lo - 1):
        if x[j, 6] and y[j, 20]:
            if not blocks:
                lshock = lshock.copy()
                rshock = rshock.copy()
            lshock[lo + j + 1, 0] = -1
            blocks += 1
            x = engine.walk(t, bl, il, lo, end, mode, lshock, 3)[1]
        if y[j, 6] and x[j, 20]:
            if not blocks:
                lshock = lshock.copy()
                rshock = rshock.copy()
            rshock[lo + j + 1, 0] = -1
            blocks += 1
            y = engine.walk(t, br, ir, lo, end, mode, rshock, 3)[1]
    return x, y, blocks


def mandate(day, pair):
    s = pair.share
    if isinstance(s, dict):
        k = sorted(s)
        ix = np.searchsorted(k, day, side="right") - 1
        assert ix.min() >= 0
        return np.array([s[i] for i in k])[ix].astype(float)
    return np.full(len(day), float(s))


@njit(cache=True)
def adjust(x, y, base, method, window):
    if method == 0:
        return base
    # 截至信号日的两份原账户收益。复位转账不计为盈亏，全部方案不满 121 日用等权。
    out = np.full(len(x), 0.5)
    for i in range(120, len(x)):
        if x[i, 5] or y[i, 5] or not (x[i, 6] or y[i, 6]):
            continue
        first = max(0, i + 1 - window)
        n = i + 1 - first
        mu1 = mu2 = xx = xy = yy = xs = ys = 0.0
        for j in range(first, i + 1):
            a = x[j, 19]
            c = y[j, 19]
            mu1 += a
            mu2 += c
            xx += a * a
            xy += a * c
            yy += c * c
            xs += min(0.0, a) ** 2
            ys += min(0.0, c) ** 2
        xx = max(0.0, xx - mu1 * mu1 / n)
        yy = max(0.0, yy - mu2 * mu2 / n)
        xy -= mu1 * mu2 / n
        if method == 1:
            den = np.sqrt(xx) + np.sqrt(yy)
            w = np.sqrt(yy) / den if den > 1e-11 else 0.5
        elif method == 2:
            den = np.sqrt(xs) + np.sqrt(ys)
            w = np.sqrt(ys) / den if den > 1e-11 else 0.5
        elif method == 3:
            den = xx + yy - 2 * xy
            w = (yy - xy) / den if den > 1e-11 else 0.5
        else:
            left = x[i, 0] / (x[first - 1, 0] if first else 1.0)
            right = y[i, 0] / (y[first - 1, 0] if first else 1.0)
            w = 0.5 + 0.25 * np.tanh(np.log(left / right))
        out[i] = max(0.25, min(0.75, w))
    return out


@njit(cache=True)
def assemble(x, y, target, reset, full=True):
    """按逐日现金与原股数同步缩放。两个主仓各最多一张买入，未清不算胜负。"""
    n = len(x)
    scale0 = target[0]
    scale1 = 1 - scale0
    prev = peak = 1.0
    pxid = pyid = duplicate = 0
    common_cost = first_sale = 0.0
    received = 0
    held = closed = win = multi = 0
    draw = mu = sq = neg = gross = maximum = worst = 0.0
    book = np.zeros((n if full else 0, 25))
    for i in range(n):
        move = (
            reset
            and i > 0
            and not (x[i - 1, 5] or y[i - 1, 5])
            and (x[i - 1, 6] > 0 or y[i - 1, 6] > 0)
        )
        if move:
            scale0 = prev * target[i - 1] / x[i - 1, 0]
            scale1 = prev * (1 - target[i - 1]) / y[i - 1, 0]
        cost = scale0 * x[i, 10] + scale1 * y[i, 10]
        give = scale0 * x[i, 11] + scale1 * y[i, 11]
        sold = won = 0
        if x[i, 3]:
            if pxid == duplicate and duplicate:
                first_sale += scale0 * x[i, 11]
                received += 1
            else:
                sold += 1
                won += int(x[i, 4])
            pxid = 0
        if y[i, 3]:
            if pyid == duplicate and duplicate:
                first_sale += scale1 * y[i, 11]
                received += 1
            else:
                sold += 1
                won += int(y[i, 4])
            pyid = 0
        if received == 2:
            sold += 1
            won += int(first_sale / common_cost > 1.0 + 1e-11)
            received = duplicate = 0
            first_sale = 0.0
        if x[i, 7]:
            pxid = i + 1
        if y[i, 7]:
            pyid = i + 1
        if x[i, 7] and y[i, 7]:
            if duplicate or received:
                raise ValueError("同日同股归并存在旧记录")
            duplicate = i + 1
            common_cost = cost
        held += int(max(x[i, 7], y[i, 7])) - sold
        if held != (int(pxid > 0) + int(pyid > 0) - int(pxid > 0 and pxid == pyid)):
            raise ValueError("持股数与分笔交易不符")
        nav = scale0 * x[i, 0] + scale1 * y[i, 0]
        cash = scale0 * x[i, 1] + scale1 * y[i, 1]
        pos = 1.0 - cash / nav
        r = nav / prev - 1
        peak = max(peak, nav)
        dd = 1.0 - nav / peak
        draw = max(draw, dd)
        mu += r
        sq += r * r
        neg += min(0.0, r) ** 2
        gross += pos
        maximum = max(maximum, pos)
        worst = min(worst, r)
        multi += int(held > 1)
        closed += sold
        win += won
        if full:
            z = book[i]
            z[0] = nav
            z[1] = cash
            z[2] = cost
            z[3] = give
            z[4] = pos
            z[5] = dd
            z[6] = x[i, 6] + y[i, 6]
            z[7] = max(x[i, 7], y[i, 7])
            z[8] = sold
            z[9] = won
            z[10] = x[i, 8] + y[i, 8]
            z[11] = held
            z[12] = 0.0
            z[13] = scale0
            z[14] = scale1
            z[15] = scale0 * x[i, 0] / nav
            z[16] = x[i, 6]
            z[17] = y[i, 6]
            z[18] = int(x[i, 7] > 0 and y[i, 7] > 0)
            z[19] = x[i, 7]
            z[20] = y[i, 7]
            z[21] = x[i, 3]
            z[22] = y[i, 3]
            z[23] = int(move)
            z[24] = target[i]
        prev = nav
    vol = np.sqrt(max(0.0, (sq - mu**2 / n) * 242 / max(n - 1, 1)))
    return book, np.array(
        [
            prev - 1,
            draw,
            win / max(1, closed),
            closed,
            win,
            vol,
            mu * 242 / n / max(vol, 1e-12),
            gross / n,
            mu * 242 / n / max(1e-12, np.sqrt(242 * neg / n)),
            multi,
            maximum,
            worst,
        ]
    )


def param(p):
    if p.policy == "fixed":
        return 0, 0
    name, n = p.policy.split("_")
    return DYNAMIC.index(name) + 1, int(n)


def clocks(t, p):
    return (*engine.clock(t, p.left), *engine.clock(t, p.right))


def view(t, p, start=b.G, mode="matched", end=0, *, shocks=None):
    lo, hi = t.day.searchsorted([start, end or 20990101])
    assert hi > lo
    plan = clocks(t, p)
    assert all(
        (len(v) == 1 and v[0] >= 0) or v[lo:hi].min() >= 0 for v in (plan[1], plan[3])
    )
    if shocks is None:
        empty = np.zeros((hi, 2), np.int32)
        shocks = empty, empty
    x, y, conflicts = independent(t, *plan, lo, hi, SCENES.index(mode), *shocks)
    dates = t.day[lo:hi]
    weights = adjust(x, y, mandate(dates, p), *param(p))
    d, res = assemble(x, y, weights, p.reset)
    g = pd.DataFrame(d, columns=DAYS, index=pd.Index(dates, name="day"))
    # 信号日的申报份额按该晚复位后的本金折算，不得用明日实际成交反算。
    left = g.left_fraction.to_numpy().copy()
    if p.reset:
        update = (g.held == 0) & (g.orders > 0)
        left[update] = weights[update]
    g["reserved"] = x[:, 9] * left + (1 - left) * y[:, 9]
    before = g.cash.shift(fill_value=1)
    assert g.cash.min() >= -1e-10 and g.held.max() <= 2
    assert np.all(g.reserved * g.nav <= g.cash + 1e-10)
    assert np.all(g.used <= (g.reserved * g.nav).shift(fill_value=0) + 1e-10)
    assert np.all(g.used <= before + 1e-10)
    np.testing.assert_allclose(g.cash, before - g.used + g.release, atol=1e-10)
    assert np.all(g.sold <= g.held.shift(fill_value=0))
    assert np.all(g.held == (g.bought - g.sold).cumsum())
    return g, dict(zip(FIELDS, res, strict=True)), int(conflicts)


def overlap(g):
    return {
        "shared": int(g.both.sum()),
        "left_only": int((g.left_bought - g.both).sum()),
        "right_only": int((g.right_bought - g.both).sum()),
        "resets": int(g.reset.sum()),
        "left_avg": g.left_fraction.mean(),
        "left_min": g.left_fraction.min(),
        "left_max": g.left_fraction.max(),
        "max_reserved": g.reserved.max(),
    }
