"""多仓日账。按时钟前进，规划与撮合分离。速度版同时输出单独检查所需的日表。"""

from __future__ import annotations

from math import log, sqrt

import numpy as np
import pandas as pd
from numba import njit, prange

from .rules import SCENES, SIDE
from .universe import G, R

SIDES = np.array(SIDE, np.int32)

DAY_FIELDS = "nav cash dd sold won held orders bought delayed fraction used release additional added trigger verdict gross current maxcorr worst".split()
FIELDS = "score gain dd win n vol sharpe active gross added multi trimmed orders maxheld worst cashmin kept nweak downside mean".split()
# verdict 是按先后顺序的首个拒绝原因。当晚仓位包含已触发卖出的股票。
WHY = ("no_signal", "order", "full", "same", "filter", "cash", "risk")


@njit(cache=True)
def fill(row, dep, day, mode, buy, bp, fail):
    """无量纲净值用整分价格和当天复权因子计。只在相应委托实际存在时调用。"""
    ref, op, hi, lo, upper, floor = (
        int(row[0]),
        int(row[1]),
        int(row[2]),
        int(row[3]),
        int(row[5]),
        int(row[6]),
    )
    if not 0 < floor < ref < upper < 9999900 or row[7] <= 0:
        return 0, 0
    if buy:
        if not row[9]:
            return 0, 0
        quote = min(upper - 1, (ref * (10000 - bp) - 1) // 10000)
        if quote < floor:
            return 0, 0
    else:
        quote = (
            floor
            if bp < 0
            else max(floor, min(upper - 1, (ref * (10000 + bp) + 9999) // 10000))
        )
    if fail or lo <= 0 or op < floor or op > upper:
        return quote, 0
    direct = bool(row[12]) and not (mode in (1, 10, 12, 15) and day < R)
    extra = int(mode == 5)
    if buy:
        if lo >= quote - extra:
            return quote, 0
        opening = direct and op < quote
    else:
        if (
            not (row[10] or (row[11] and op == floor and mode != 8))
            or hi <= quote + extra
        ):
            return quote, 0
        opening = direct and op > quote
    if not opening:
        if mode in (13, 15):
            return quote, 0
        if mode in (2, 3, 4, 10, 11, 12):
            loc = (2 if mode == 3 else (6 if mode == 4 else 4)) + int(not buy)
            bound = dep[loc]
            if bound < 0:
                if mode in (10, 11):
                    return quote, 0
            elif (buy and bound >= quote) or (not buy and bound <= quote):
                return quote, 0
    unfavorable = not direct or mode == 9
    tick = int(mode in (6, 10))
    px = (
        min(quote, hi if unfavorable else min(op + tick, hi))
        if buy
        else max(quote, lo if unfavorable else max(op - tick, lo))
    )
    return quote, px


@njit(cache=True, inline="always")
def permit(
    test,
    count,
    other,
    age,
    green,
    pending,
    c20,
    c60,
    k,
    weak,
    near,
    leader,
    wasK,
    wasWeak,
):
    if count == 0 or test == 0:
        return True
    if test == 1:
        return other
    if test == 2:
        return age >= 2
    if test == 3:
        return age >= 4
    if test == 4:
        return green
    if test == 5:
        return pending
    if test == 6:
        return c20 < 0.4
    if test == 7:
        return c60 < 0.4
    if test == 8:
        return not k
    if test == 9:
        return not weak
    if test == 10:
        return green or pending
    if test == 11:
        return not green
    if test == 12:
        return near
    if test == 13:
        return c20 <= 0
    if test == 14:
        return not green or pending
    if test == 15:
        return leader
    if test == 16:
        return not leader
    if test == 17:
        return not pending
    if test == 18:
        return not k and c20 < 0.4
    if test == 19:
        return not weak and age >= 2
    if test == 20:
        return wasK and not k
    if test == 21:
        return (wasK or pending) and not k
    if test == 22:
        return wasWeak and not weak
    if test == 23:
        return (wasWeak or pending) and not weak
    if test == 24:
        return (not green and age >= 3) or pending
    if test == 25:
        return age >= 3
    if test == 26:
        return (not green or pending) and c20 < 0.4
    if test == 27:
        return (not green or pending) and leader
    if test == 28:
        return (not green or pending) and not weak
    if test == 29:
        return not green and wasK and not k
    if test == 30:
        return (not green or pending) and not leader
    if test == 31:
        return near and not k
    if test == 32:
        return (not green and age >= 2) or pending
    if test == 33:
        return not green and age <= 3
    if test == 34:
        return not green and k
    return pending and not leader


@njit(cache=True, inline="always")
def terms(pr, leg, add):
    slot = int(pr[20]) if add else 0
    if slot > 0:
        s = SIDES[slot]
        return int(s[0]), int(s[1 + leg]), int(s[3]), int(s[4]), int(s[5])
    return (
        int(pr[leg]),
        int(pr[2 + leg]),
        int(pr[4]) if leg else 0,
        int(pr[5]),
        int(pr[6]),
    )


@njit(cache=True)
def walk(t, book, ix, low, end, mode, shock, keep):
    # ix 存的是每晚允许用于当晚新增的策略行号。固定策略时仅传一个元素。
    n = end - low
    cash = peak = nav = prev = 1.0
    month = t.day[low] // 100
    mnav = 1.0
    best1 = best2 = 0.0
    draw = ret = sq = gross = exposed = bad = 0.0
    mincash = 1.0
    worst = 0.0
    orders = wins = closed = active = entries = adds = combined = highheld = (
        lowcount
    ) = 0
    # 浮盈必须大于净值的 1e−11，消除复权四舍五入使平盘误入浮盈分支。
    # 未成交的买单按前一晚金额冻结。资金永远不会来自同一早上的卖出。
    pending = -1
    money = 0.0
    add = False
    pos = np.empty(8, np.int32)
    units = np.empty(8)
    cost = np.empty(8)
    best = np.empty(8)
    due = np.empty(8, np.int32)
    calm = np.zeros(8, np.bool_)
    role = np.empty(8, np.bool_)
    last = np.zeros((6, 64))
    count = np.zeros(6, np.int32)
    logbook = np.zeros(
        (
            n if keep == 1 or keep == 3 else (15 if keep == 2 else 0),
            21 if keep == 3 else 20,
        )
    )
    qpos = -1
    qprev = -1
    static = len(ix) == 1
    for i in range(low, end):
        day = t.day[i]
        if day // 100 != month:
            g = log(nav / mnav)
            if g > best1:
                best2, best1 = best1, g
            elif g > best2:
                best2 = g
            month = day // 100
            mnav = nav
        bought = sold = won = delay = posted = trigger = extra = 0
        used = released = 0.0
        if pending >= 0:
            j = pending
            leg = t.leg[j]
            c = t.code[j]
            pr = book[ix[0 if static else j]]
            q = t.bars[i, c]
            bp = (50 if leg == 0 else 0) + terms(pr, leg, add)[0]
            failed = (mode == 14 and orders % 5 == 0) or (
                len(shock) > 0 and (shock[i, 0] == -1 or shock[i, 0] == c + 1)
            )
            limit, px = fill(q, t.depth[i, c], day, mode, True, bp, failed)
            if px > 0:
                used = money * px / limit
                cash -= used
                mincash = min(mincash, cash / prev)
                cost[active] = px * 0.01 * q[7]
                units[active] = used / cost[active]
                best[active] = cost[active]
                due[active] = -1
                calm[active] = False
                pos[active] = j
                role[active] = add
                active += 1
                bought = 1
                entries += 1
                extra = int(add)
                adds += extra
            pending = -1
        # 一旦建仓，按信号日排序，多个平仓同时发生时也按此顺序记入历史。
        k = 0
        value = floating = 0.0
        wasK = wasWeak = False
        primary = False
        same = False
        other = True
        age = 999999
        hasdue = near = False
        c20 = c60 = -1.0
        new = t.code[i]
        for a in range(active):
            j = pos[a]
            c = t.code[j]
            leg = t.leg[j]
            pr = book[ix[0 if static else j]]
            q = t.bars[i, c]
            _, life, trail, lift, wait = terms(pr, leg, role[a])
            if due[a] >= 0 and i >= due[a] + int(mode in (7, 14)):
                bp = lift if calm[a] and i - due[a] < wait else -1
                failed = len(shock) > 0 and (shock[i, 1] == -1 or shock[i, 1] == c + 1)
                _, px = fill(q, t.depth[i, c], day, mode, False, bp, failed)
                if px > 0:
                    got = px * 0.01 * q[7]
                    cash += units[a] * got
                    released += units[a] * got
                    ratio = got / cost[a]
                    sold += 1
                    won += int(ratio > 1.0 + 1e-11)
                    for op in range(2):
                        ring = leg + op * (2 + 2 * int(role[a]))
                        last[ring, count[ring] % 64] = ratio
                        count[ring] += 1
                    continue
                delay += 1
            mark = q[8]
            if not mark > 0:
                raise ValueError("持仓当日缺盯市")
            best[a] = max(best[a], mark)
            value += units[a] * mark
            floating += units[a] * (mark - cost[a])
            primary = primary or not role[a]
            maturity = i - j >= life
            if due[a] < 0 and (
                maturity or (trail > 0 and mark <= best[a] * (1 - trail * 0.01 + 1e-11))
            ):
                trigger += 1
                due[a] = i + 1
                calm[a] = maturity and wait > 0 and t.calm[i]
            if new >= 0:
                wasK = wasK or t.skip[j]
                wasWeak = wasWeak or t.weak[j]
                same = same or c == new
                other = other and t.leg[i] != leg
                age = min(age, i - j)
                hasdue = hasdue or due[a] >= 0
                near = near or due[a] >= 0 or (i - j + 1 >= life)
                c20 = max(c20, t.corr[0, i, c])
                c60 = max(c60, t.corr[1, i, c])
            if a != k:
                pos[k] = pos[a]
                role[k] = role[a]
                units[k] = units[a]
                cost[k] = cost[a]
                best[k] = best[a]
                due[k] = due[a]
                calm[k] = calm[a]
            k += 1
        active = k
        nav = cash + value
        peak = max(peak, nav)
        dd = 1 - nav / peak
        draw = max(draw, dd)
        daily = nav / prev - 1.0
        worst = min(worst, daily)
        ret += daily
        sq += daily * daily
        if daily < 0:
            bad += daily * daily
        gross += value / nav
        prev = nav
        wins += won
        closed += sold
        exposed += int(active > 0)
        combined += int(active >= 2)
        highheld = max(highheld, active)
        verdict = 0
        fraction = 0.0
        if new >= 0:
            pr = book[ix[0 if static else i]]
            addon = primary if pr[19] > 0 else active > 0
            gate = int(pr[21]) if addon and pr[21] >= 0 else int(pr[7])
            adj = t.budget[gate, int(pr[8]), i]
            if adj > 0.0:
                if active >= int(pr[9]):
                    verdict = 2
                elif same:
                    verdict = 3
                elif addon and not permit(
                    int(pr[13]),
                    active,
                    other,
                    age,
                    floating > 1.0e-11 * nav,
                    hasdue,
                    c20,
                    c60,
                    t.skip[i],
                    t.weak[i],
                    near,
                    t.leg[i] == 0,
                    wasK,
                    wasWeak,
                ):
                    verdict = 4
                else:
                    ring_id = t.leg[i] + (2 + 2 * int(addon) if pr[19] == 1 else 0)
                    window = int(pr[14])
                    small = False
                    if window > 0 and count[ring_id] >= window:
                        comp = 1.0
                        for h in range(window):
                            comp *= last[ring_id, (count[ring_id] - window + h) % 64]
                        small = comp < 1.0 - 1e-11
                    weight = pr[10] * adj * (0.5 if small else 1.0) * pr[16]
                    if addon:
                        weight *= pr[12]
                        if pr[17] > 0:
                            weight *= max(0.0, 1.0 - pr[17] * max(c20, 0.0))
                    if pr[18] > 0 and dd >= pr[18]:
                        weight *= 0.5
                    money = min(cash, nav * pr[11] - value, weight * nav)
                    if money <= 0 or money / nav < pr[15] - 1.0e-12:
                        verdict = 5
                    else:
                        verdict = 1
                        fraction = money / nav
                        add = addon
                        posted = int(add)
                        pending = i
                        orders += 1
                        lowcount += int(small)
        if keep == 2:
            # 仅全注册制后的多重检验使用，累计已见的当季日收益。任何仓位决策都不读取此表。
            curr = day // 10000 * 4 + (day // 100 % 100 - 1) // 3
            if curr != qprev:
                qprev = curr
                qpos += 1
            logbook[qpos, 0] += daily
            logbook[qpos, 1] = nav
        if keep == 1 or keep == 3:
            z = logbook[i - low]
            z[0] = nav
            z[1] = cash
            z[2] = dd
            z[3] = sold
            z[4] = won
            z[5] = active
            z[6] = int(verdict == 1)
            z[7] = bought
            z[8] = delay
            z[9] = fraction
            z[10] = used
            z[11] = released
            z[12] = posted
            z[13] = extra
            z[14] = trigger
            z[15] = verdict
            z[16] = value / nav
            z[17] = floating
            z[18] = c20
            z[19] = daily
            if keep == 3:
                z[20] = int(same)
    g = log(nav / mnav)
    if g > best1:
        best2, best1 = best1, g
    elif g > best2:
        best2 = g
    v = sqrt(max(0.0, (sq - ret * ret / n) / max(n - 1, 1)) * 242.0)
    sharpe = ret * 242.0 / n / max(v, 1.0e-12)
    growth = (log(nav) - best1 - best2) * 242 / n
    score = (
        0.6 * growth / (v + 0.03)
        + 0.25 * growth / (draw + 0.06)
        + 1.5 * ((wins + 5.0) / (closed + 10.0) - 0.5)
        + 0.5 * growth
        - draw
    )
    return (
        score,
        nav - 1,
        draw,
        wins / (closed if closed > 0 else 1),
        float(closed),
        v,
        sharpe,
        exposed / n,
        gross / n,
        float(adds),
        float(combined),
        growth,
        float(orders),
        float(highheld),
        worst,
        mincash,
        float(entries),
        float(lowcount),
        sqrt(242.0 * bad / n),
        ret * 242.0 / n,
    ), logbook


@njit(parallel=True, cache=True)
def grid(t, books, start, stop, mode, cols):
    m = np.empty((len(books), len(cols)))
    shock = np.empty((0, 2), np.int32)
    for j in prange(len(books)):
        ix = np.empty(1, np.int32)
        ix[0] = j
        out, _ = walk(t, books, ix, start, stop, mode, shock, False)
        for k, c in enumerate(cols):
            m[j, k] = out[c]
    return m


def clock(t, r):
    if isinstance(r, dict):
        starts = sorted(r)
        ix = np.searchsorted(starts, t.day, side="right").astype(np.int32) - 1
        return np.array([r[s] for s in starts], float), ix
    return np.array([r], float), np.zeros(1, np.int32)


def sim(t, r, start=G, mode="matched", stop=0, shock=None, keep=True):
    books, ix = clock(t, r)
    lo, hi = t.day.searchsorted([start, stop or 20990101])
    assert lo < hi and min(ix if len(ix) == 1 else ix[lo:hi]) >= 0
    assert np.all((books[:, 9] <= 8) & (books[:, 14] <= 64))
    if shock is None:
        shock = np.empty((0, 2), np.int32)
    else:
        assert shock.shape == (len(t.day), 2)
    out, raw = walk(t, books, ix, lo, hi, SCENES.index(mode), shock, keep)
    row = dict(zip(FIELDS, out, strict=True))
    assert row["cashmin"] >= -1e-10
    if keep:
        return pd.DataFrame(
            raw, columns=DAY_FIELDS, index=pd.Index(t.day[lo:hi], name="day")
        ), row
    return row
