"""无换股账户。每侧一个持仓，两个独立退出队列。保留旧账本的列、空槽和拒单码以便逐项核对。"""

from __future__ import annotations

from math import log, sqrt

import numpy as np
import pandas as pd
from numba import njit, prange

from research.rotation_v4_20261220.engine import (
    DAYS,
    FIELDS,
    N_B,
    N_DAY,
    N_L,
    NSTAT,
    closed_ratio,
    faults,
    match,
    mode_arg,
)
from research.rotation_v4_20261220.engine import (
    VERDICT as VERDICT,
)
from research.rotation_v4_20261220.inputs import Feed

from . import rules as r
from .decisions import action, candidate, fraction, prepare
from .inputs import FIRST


@njit(cache=True)
def trade(
    feed,
    book,
    weights,
    index,
    lo,
    end,
    mode,
    lag,
    ev,
    stats,
    days,
    banks,
    lots,
    changes,
):
    """每次只看第 i 行及已经发生的交易。完整日志开关不进入任何指令判定。"""
    details = len(days) > 0
    trace = len(changes) > 0
    t = feed.t
    cash = np.full(2, 0.5)
    hist = np.ones((2, 2, 12))
    cnt = np.zeros((2, 2), np.int32)
    # 沿用旧账本 0、2 两个槽。1、3 永远为空，仅为逐日比对保留。
    sig = np.full(4, -1, np.int32)
    due = np.full((4, 2), -1, np.int32)
    improved = np.zeros((4, 2), np.bool_)
    cutonce = np.zeros((4, 2), np.bool_)
    limits = np.zeros(4, np.int32)
    units = np.zeros(4)
    basis = np.zeros(4)
    high = np.zeros(4)
    amount = np.zeros(4)
    paid = np.zeros(4)
    prior_mark = np.zeros(4)
    pieces = np.zeros((4, 2))
    group = np.zeros((end - lo + 1, 4))  # 成本、未清侧数、累计卖收、对数贡献
    freeze = np.zeros(2)
    ratio = np.zeros(2)
    bp = np.zeros(2, np.int32)
    holding = np.zeros(2)
    value = np.zeros(2)
    profit = np.zeros(4)
    today = np.zeros(4, np.int32)
    # 最大天数放足压力情况。集中度按实际成本/成交前净值计。
    ages = np.zeros(64)
    split_sales = 0
    scale = np.zeros(4)
    nav = prev = peak = 1.0
    dd = rs = rsq = exposure = worst = 0.0
    n = won = comments = early = extra = attempts = delays = reject = 0
    biggest = second = third = 0.0
    year = t.day[lo] // 10000
    last_year = 1.0
    weakest = 1e20
    for i in range(lo, end):
        row = i - lo
        if t.day[i] // 10000 != year:
            weakest = min(weakest, prev / last_year - 1)
            last_year = prev
            year = t.day[i] // 10000
        if (
            not details
            and t.code[i] < 0
            and freeze[0] == 0
            and freeze[1] == 0
            and sig[0] + sig[2] == -2
        ):
            if trace:
                changes[row] = 0.0
            continue
        bought = posted = renewed = sold = winner = delay = submitted = expired = 0
        used = release = 0.0
        # 当天原有的持仓只剩收盘处理时再释放空位。买卖不交换资格。
        for j in range(2):
            if freeze[j] <= 0:
                continue
            s = i - 1
            c = t.code[s]
            p = book[index[s], j]
            k = j * 2
            assert sig[k] < 0 and freeze[j] <= cash[j] + 1e-10
            fail = ev[i, 0] in (-1, c + 1) or ev[i, 10] == j + 1
            limit, px = match(t, i, c, mode, True, bp[j], fail, ev[i, 6])
            if details:
                ll = lots[row, k]
                ll[0] = s + 1
                ll[7] = 1
                ll[8] = px
                ll[9] = limit
            if px > 0:
                part = 0.01 * ev[i, 4] if ev[i, 4] > 0 else 1.0
                cost = px * 0.01 * t.bars[i, c, 7]
                charge = freeze[j] * px / limit * part
                cash[j] -= charge
                assert cash[j] >= -1e-9
                used += charge
                bought += 1
                sig[k] = s
                limits[k] = 0
                basis[k] = cost
                high[k] = cost
                units[k] = charge / cost
                amount[k] = charge
                scale[k] = charge / prev
                paid[k] = prior_mark[k] = 0.0
                pieces[k, 0] = 0.01 * p[19] if not t.leg[s] else 0.0
                pieces[k, 1] = 1.0 - pieces[k, 0]
                for z in range(2):
                    due[k, z] = -1
                    cutonce[k, z] = improved[k, z] = False
                group[s - lo, 0] += charge
                group[s - lo, 1] += 1
                if details:
                    lots[row, k, 1] = charge
            else:
                reject += 1
            freeze[j] = 0.0
        value[0] = value[1] = 0.0
        holding[0] = holding[1] = 0.0
        stock_block = False
        for j in range(2):
            k = 2 * j
            s = sig[k]
            if s < 0:
                today[k] = 0
                continue
            c = t.code[s]
            leg = t.leg[s]
            age = i - s
            p = book[index[s], j]
            today[k] = s + 1
            flow = 0.0
            if details:
                ll = lots[row, k]
                ll[0] = s + 1
                ll[4] = units[k]
                ll[5] = basis[k]
                ll[25] = age
                ll[26] = amount[k]
            for z in range(2):
                if pieces[k, z] <= 0 or due[k, z] < 0 or i < due[k, z] + lag:
                    continue
                assert age >= 2
                fir = due[k, z]
                off = p[6] if improved[k, z] and i - fir < p[7] else -1
                defect = ev[i, 3]
                fail = ev[i, 1] == -1 or ev[i, 1] == c + 1 or ev[s, 8] == i + 1
                if i == fir + lag:
                    fail = (
                        fail
                        or defect == 2
                        or (defect == 4 and z == 0)
                        or (defect == 5 and z == 1)
                    )
                ask, px = match(t, i, c, mode, False, off, fail, ev[i, 6])
                submitted += 1
                if details:
                    ll[14 + z] = ask
                    ll[16 + z] = px
                if px > 0:
                    share = pieces[k, z]
                    if ev[i, 5] > 0 and not cutonce[k, z]:
                        share *= 0.01 * ev[i, 5]
                        cutonce[k, z] = True
                    pieces[k, z] -= share
                    flow += units[k] * share * (px * 0.01 * t.bars[i, c, 7])
                    if details:
                        ll[12 + z] = share
                else:
                    delay += 1
                    if details:
                        ll[24] += 1
            cash[j] += flow
            release += flow
            paid[k] += flow
            group[s - lo, 2] += flow
            rest = pieces[k, 0] + pieces[k, 1]
            px = t.bars[i, c, 8]
            assert px > 0 or rest == 0
            value[j] += rest * units[k] * px
            profit[k] = (
                flow
                + rest * units[k] * px
                - prior_mark[k]
                - (amount[k] if age == 1 else 0.0)
            )
            prior_mark[k] = rest * units[k] * px
            if rest > 0 and flow > 0:
                split_sales += 1
            if rest <= 0:
                hist[j, leg, cnt[j, leg] % 12] = paid[k] / amount[k]
                cnt[j, leg] += 1
                sig[k] = -1
                group[s - lo, 1] -= 1
            else:
                holding[j] += 1
                if c == t.code[i]:
                    stock_block = True
                high[k] = max(high[k], px)
            if details:
                ll[2] = flow
                ll[3] = prior_mark[k]
                ll[27] = profit[k]
                for z in range(2):
                    ll[10 + z] = pieces[k, z]

        # 在这个位置所有当天成交都已结算。提前触发和常规到期都只在次日或以后报单。
        for k in range(0, 4, 2):
            s = sig[k]
            if s < 0:
                if details and today[k] > 0:
                    for z in range(2):
                        lots[row, k, 20 + z] = due[k, z] + 1
                        lots[row, k, 22 + z] = int(improved[k, z])
                continue
            j = k // 2
            p = book[index[s], j]
            c = t.code[s]
            leg = t.leg[s]
            age = i - s
            if details:
                ll = lots[row, k]
            a, b, upgrade, extend, h, m, limit = action(
                feed, p, i, s, c, basis[k], high[k], limits[k], ev[s, 2]
            )
            limits[k] = limit
            remains = False
            any_due = False
            for z in range(2):
                if pieces[k, z] <= 0:
                    continue
                if due[k, z] < 0:
                    cause = a if z == 0 else b
                    if cause:
                        due[k, z] = i + 1 + int(ev[s, 9] == age)
                        improved[k, z] = upgrade
                        if age < max(1, p[3 + leg] + ev[s, 2]):
                            early += 1
                        if cause in (1, 6, 7, 9, 10, 12, 13):
                            expired += 1
                        if leg == 0:
                            ages[min(63, age)] += scale[k] * pieces[k, z]
                        if details:
                            ll[18 + z] = cause
                if due[k, z] >= 0:
                    any_due = True
                else:
                    remains = True
            # 同晚若利润保护已经触发所有余份，不把满足强势条件误算为实际续持。
            if remains:
                renewed += extend
            if details:
                ll[6] = high[k]
                ll[29] = h
                ll[30] = limit
                ll[31] = m
                ll[32] = extend if remains else 0
                ll[34] = int(any_due)
                for z in range(2):
                    ll[20 + z] = due[k, z] + 1
                    ll[22 + z] = int(improved[k, z])
        gross = value[0] + value[1]
        liquid = cash[0] + cash[1]
        nav = liquid + gross
        peak = max(peak, nav)
        drop = 1.0 - nav / peak
        dd = max(dd, drop)
        daily = nav / prev - 1
        if trace:
            changes[row] = daily
        rs += daily
        rsq += daily * daily
        worst = min(worst, daily)
        exposure += gross / nav
        factor = (
            log(nav / prev) / (nav - prev)
            if abs(nav - prev) > 1e-11 * prev
            else 1.0 / prev
        )
        for k in range(0, 4, 2):
            if today[k] == 0:
                continue
            k0 = today[k] - 1 - lo
            group[k0, 3] += factor * profit[k]
            if details:
                lots[row, k, 28] = factor * profit[k]
        # 当日完成的合并交易只记一次。总回款、对数贡献不参与策略交易判断。
        for k in range(0, 4, 2):
            if today[k] == 0:
                continue
            k0 = today[k] - 1 - lo
            if group[k0, 1] == 0.0:
                group[k0, 1] = -1.0
                sold += 1
                winner += int(group[k0, 2] > group[k0, 0] * (1.0 + 1e-11))
                g = group[k0, 3]
                if g > biggest:
                    third, second, biggest = second, biggest, g
                elif g > second:
                    third, second = second, g
                elif g > third:
                    third = g
        n += sold
        won += winner
        prev = nav
        held = holding[0] + holding[1]
        reset = 0
        target = 0.0
        if t.code[i] >= 0:
            for j in range(2):
                p = book[index[i], j]
                mult, bid = candidate(feed, p, i)
                local = cash[j] + value[j]
                leg = t.leg[i]
                histmult = closed_ratio(hist, cnt, j, leg)
                full = min(0.625, (0.25 if histmult < 1.0 - 1e-11 else 0.5) * mult)
                quota = full
                reason = 0
                if mult <= 0:
                    reason = 7 if t.budget[0, p[0], i] > 0 else 0
                elif stock_block:
                    reason = 3
                elif holding[j]:
                    reason = 5
                else:
                    quota = min(quota, cash[j] / local)
                    if quota < 0.05 - 1e-12:
                        reason = 6
                    else:
                        ratio[j] = quota
                        bp[j] = bid
                        reason = 1
                        posted += 1
                if reason != 1:
                    ratio[j] = 0.0
                if details:
                    bb = banks[row, j]
                    bb[3] = bid
                    bb[4] = reason
                    bb[6] = full
                    bb[7] = 1.0
                    bb[9] = feed.m[i, p[10]]
                    bb[10] = histmult
            if posted and not held:
                reset = 1
                target = fraction(feed, weights[index[i]], i)
                cash[0] = nav * target
                cash[1] = nav - cash[0]
            for j in range(2):
                freeze[j] = ratio[j] * (cash[j] + value[j])
                assert freeze[j] <= cash[j] + 1e-10
        comments += posted
        extra += renewed
        attempts += submitted
        delays += delay
        if details:
            for j in range(2):
                bb = banks[row, j]
                bb[0] = cash[j]
                bb[1] = value[j]
                bb[2] = freeze[j]
                bb[11] = holding[j]
                bb[12] = cnt[j, 0]
                bb[13] = cnt[j, 1]
            out = days[row]
            out[0] = nav
            out[1] = liquid
            out[2] = drop
            out[3] = sold
            out[4] = winner
            out[5] = held
            out[6] = posted
            out[7] = bought
            out[8] = used
            out[9] = release
            out[10] = gross / nav
            out[11] = freeze[0] + freeze[1]
            out[12] = reset
            out[13] = (cash[0] + value[0]) / nav
            out[16] = expired
            out[17] = renewed
            out[18] = delay
            out[19] = submitted
    count = end - lo
    vol = sqrt(max(0.0, 242.0 * (rsq - rs * rs / count) / max(1, count - 1)))
    logs = log(nav)
    total = max(ages.sum(), 1e-12)
    stats[0] = nav - 1
    stats[1] = dd
    stats[2] = won / max(1, n)
    stats[3] = n
    stats[4] = rs * 242 / count / max(1e-10, vol)
    stats[5] = vol
    stats[6] = exposure / count
    stats[7] = worst
    stats[8] = biggest / logs if logs > 0 else 1.0
    stats[9] = (biggest + second + third) / logs if logs > 0 else 1.0
    stats[10] = ages[6] / total
    stats[11] = ages.max() / total
    stats[12] = comments
    stats[13] = stats[14] = 0
    stats[15] = early
    stats[16] = extra
    stats[17] = attempts
    stats[18] = delays
    stats[19] = reject
    stats[20] = min(weakest, nav / last_year - 1.0)
    if len(stats) > NSTAT:
        stats[21] = split_sales


def split(matrix):
    n = len(r.FAST)
    return matrix[:, : 2 * n].reshape(len(matrix), 2, n), matrix[:, 2 * n :]


def run(data, policy, start=FIRST, mode="matched", shock=None, end=None):
    x = prepare(data).feed
    lo = data.lo(start)
    hi = data.lo(end) if end else len(data.days)
    n = hi - lo
    matrix, index = r.book(data.t, policy)
    both, weights = split(matrix)
    assert n > 1 and index[lo] >= 0
    s = np.empty(NSTAT)
    y = np.zeros((n, N_DAY))
    b = np.zeros((n, 2, N_B))
    logbook = np.zeros((n, 4, N_L))
    ev = faults(data.t) if shock is None else shock
    assert ev.shape == (len(data.days), 11)
    trade(
        x,
        both,
        weights,
        index,
        lo,
        hi,
        *mode_arg(mode),
        ev,
        s,
        y,
        b,
        logbook,
        np.empty(0),
    )
    return (
        pd.Series(s, index=FIELDS),
        pd.DataFrame(y, index=pd.Index(data.days[lo:hi], name="day"), columns=DAYS),
        b,
        logbook,
    )


@njit(cache=True, parallel=True)
def _many(t, signals, book, weights, index, lo, hi, mode, lag, ev, stats, paths):
    empty1 = np.empty((0, 0))
    empty2 = np.empty((0, 0, 0))
    for k in prange(len(book)):
        trade(
            Feed(t, signals[0], signals[1], signals[2], signals[3], signals[4]),
            book[k : k + 1],
            weights[k : k + 1],
            index,
            lo,
            hi,
            mode,
            lag,
            ev,
            stats[k],
            empty1,
            empty2,
            empty2,
            paths[k],
        )


NAMES = FIELDS + ["split_sales"]


def many(data, A, start=FIRST, mode="matched", shock=None, end=None, trace=False):
    lo = data.lo(start)
    hi = data.lo(end) if end else len(data.days)
    assert hi - lo > 1 and A.ndim == 2 and A.shape[1] == r.DIM
    ev = faults(data.t) if shock is None else shock
    assert ev.shape == (len(data.days), 11)
    idx = np.zeros(len(data.days), np.int32)
    s = np.empty((len(A), len(NAMES)))
    path = np.empty((len(A), hi - lo if trace else 0))
    _many(
        data.t,
        prepare(data).feed[1:],
        *split(np.ascontiguousarray(A, dtype=np.int32)),
        idx,
        lo,
        hi,
        *mode_arg(mode),
        ev,
        s,
        path,
    )
    assert np.isfinite(s).all()
    return (s, path) if trace else s


@njit(cache=True, parallel=True)
def _shocks(
    t, signals, book, weights, index, lo, hi, mode, lag, base, events, stats, paths
):
    empty = np.empty((0, 0, 0))
    log = np.empty((0, 0))
    for k in prange(len(events)):
        ev = base.copy()
        for j in range(events.shape[1]):
            i, key, x = events[k, j]
            if i >= 0:
                ev[i, key] = x
        trade(
            Feed(t, signals[0], signals[1], signals[2], signals[3], signals[4]),
            book,
            weights,
            index,
            lo,
            hi,
            mode,
            lag,
            ev,
            stats[k],
            log,
            empty,
            empty,
            paths[k],
        )


def shocks(
    data, plan, actions, mode="matched", start=FIRST, base=None, end=None, save=False
):
    lo = data.lo(start)
    hi = data.lo(end) if end else len(data.days)
    matrix, index = r.book(data.t, plan)
    s = np.empty((len(actions), len(NAMES)))
    x = np.ascontiguousarray(actions, dtype=np.int32).reshape(len(actions), -1, 3)
    assert np.all(x[:, :, 0] < len(data.days)) and np.all(
        np.logical_and(x[:, :, 1] >= 0, x[:, :, 1] < 11)
    )
    ev = faults(data.t) if base is None else base
    path = np.empty((len(s), hi - lo if save else 0))
    _shocks(
        data.t,
        prepare(data).feed[1:],
        *split(matrix),
        index,
        lo,
        hi,
        *mode_arg(mode),
        ev,
        x,
        s,
        path,
    )
    df = pd.DataFrame(s, columns=NAMES)
    return (df, path) if save else df
