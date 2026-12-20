"""逐日单仓账本。规则在选股日锁定，条件在已完成的持有日收盘判断。

只负责执行。开盘或盘中价格不进入 gate、报价或仓位决策。附加压力只会使预置
委托成交更差或未成，所有路径均重新选择下次空仓时的股票并更新本账户历史。
"""

from __future__ import annotations

import math
import pandas as pd
import numpy as np
from numba import njit, prange
from research.regime_v4_20261219.engine import (
    quote,
    SID,
    CAP,
    HOLD,
    TRAIL,
    NORMAL,
    LOW,
    WINDOW,
    VETO,
    LEDGER,
)
from .config import DIRECT, MODES, ZERO, states, base

EXTRA = "action affected active offered attempt passive reason age open high low close ref floor ceil factor proof sold_fen limit2 fill1 fill2 budget2 weight wait gate stopmark cost_before top_before".split()
LOG = LEDGER + EXTRA
EMPTY = np.zeros((0, 4), np.float64)


@njit(cache=True)
def gate(k, x, signal, age, maturity, cost, peak, q):
    """绝对值 1..18 为持仓条件，19 起对应 config.MARKET。停牌无 K 线不据此切换。"""
    if k == 0:
        return True
    i = abs(k)
    p = q[8]
    if i == 1:
        ok = signal > 0
    elif i == 2:
        ok = age >= maturity
    elif i <= 7:
        pct = (0, 3, 5, 10, -3)[i - 3]
        ok = p >= cost * (1.0 + pct * 0.01 - 1e-11)
    elif i in (8, 9):
        ok = p <= peak * ((0.99 if i == 8 else 0.97) + 1e-11)
    elif i == 10:
        ok = p >= peak * (1.0 - 1e-11)
    elif i <= 18:
        ref, op, hi, lo, cl = q[0], q[1], q[2], q[3], q[4]
        if min(ref, op, hi, lo, cl) <= 0 or not lo <= cl <= hi:
            return False
        if i == 11:
            ok = cl > ref
        elif i == 12:
            ok = 100 * cl >= 102 * ref
        elif i == 13:
            ok = 100 * cl <= 98 * ref
        elif i == 14:
            ok = cl > op
        elif i <= 16:
            if hi == lo:
                return False
            ok = (cl - lo) * 4 >= (2 if i == 15 else 3) * (hi - lo)
        elif i == 17:
            ok = 100 * (hi - lo) >= 5 * ref
        else:
            ok = cl == q[5] and cl > ref
    else:
        v = x[i - 19]
        if not np.isfinite(v):
            return False
        ok = v >= 0
    return ok if k > 0 else not ok


@njit(cache=True)
def price(family, bp, wait, step, failed, cost, mark, ref, low, high):
    """相对参考价或换算成本向上到分。未成交天数包括原计划遇到停牌的日子。"""
    if family not in (1, 2, 3, 7) or (family != 3 and failed >= wait):
        return low
    if family == 7:
        return high - 1
    ratio = cost / mark if family == 2 else 1.0
    raw = ref * ratio * (10000 + bp - failed * step) / 10000.0
    return min(high - 1, max(low, math.ceil(raw - 1e-8)))


@njit(cache=True)
def pay(ref, op, hi, lo, up, down, offset, verified, ticks, extra):
    """预算在观察开盘前已给定，以限价预留股数。"""
    lim = min((int(ref) * (10000 + offset) - 1) // 10000, int(up) - 1)
    if lim >= down and down <= op <= up and 0 < lo < lim - extra:
        return float(lim), min(float(lim), hi, op + ticks if verified else hi)
    return float(lim), 0.0


@njit(cache=True)
def sell(q, ask, verified, ticks, extra, lock):
    """报价穿过阈值才成交。无开盘证据按原模型的不利边界，跌停开盘检查另一路径。"""
    if not q[10] and not (q[11] and q[6] > 0 and q[1] == q[6] and not lock):
        return 0.0
    if q[2] <= ask + extra or q[3] <= 0 or q[7] <= 0:
        return 0.0
    if q[1] <= ask:
        return ask
    return max(ask, q[3], q[1] - ticks if verified else q[3])


@njit(cache=True)
def run(days, bars, plan, market, rules, lo, hi, mode, keep, perturb=EMPTY):
    """perturb 按日提供买卖失败压力及买单第二档比例和偏移，不调整选股信号。"""
    log = np.zeros((hi - lo if keep else 0, 25 + 28))
    pending = lot = due = origin = -1
    ident = 0
    cash = peak_nav = nav = 1.0
    units = cost = peak = mark = frac = 0.0
    ddmax = 0.0
    wins = n = orders = buys = held = affected = attempts = delays = 0
    gross = np.ones((2, 12))
    size = np.zeros(2, np.int32)
    active = seen = False
    family = bp = wait = condition = step = reason = 0
    strict = mode == 2 or mode == 8
    tick = int(mode == 3 or mode == 8)
    extra = int(mode == 5)
    lag = int(mode == 4)
    for t in range(lo, hi):
        day = days[t]
        oldsignal, src, deal = origin, lot, ident
        oldmark, oldcost, oldpeak = mark, cost, peak
        event, flag, why0 = family, int(active), reason
        lag0, cond = wait, condition
        buy = sold = won = order = veto = why = deferred = verify = 0
        changed = offered = attempt = passive = 0
        limit = lim2 = fill1 = fill2 = outprice = ask = sale = gain = used = paid = (
            weight
        ) = 0.0
        ref = op = high = low = close = up = down = factor = matched = 0.0
        cancel_b = cancel_s = False
        altcap = 0
        if len(perturb) > 0:
            cancel_b = perturb[t, 0] > 0
            cancel_s = perturb[t, 1] > 0
            weight = perturb[t, 2]
            altcap = int(perturb[t, 3])
        age = 0
        if pending >= 0 or lot >= 0:
            if pending >= 0:
                if pending != t - 1 or lot >= 0:
                    raise ValueError("信号时点或持仓冲突")
                src = pending
                deal = int(plan[src, SID])
                ix = 0 if len(rules) == 1 else src
                family, bp, wait, condition, step = rules[ix]
                event, lag0, cond = family, wait, condition
            age = t - src
            q = quote(bars, deal, age, day)
            ref, op, high, low, close, up, down, factor = (
                q[0],
                q[1],
                q[2],
                q[3],
                q[4],
                q[5],
                q[6],
                q[7],
            )
            matched = q[12]
            verified = mode == 1 or (
                mode != 7 and matched > 0 and (not strict or day >= DIRECT)
            )
            bounds = 0 < down < ref < up < 9999900
            if pending >= 0:
                if q[9] and bounds and not cancel_b:
                    if not 0 <= weight <= 1.0:
                        raise ValueError("分档仓位错误")
                    limit, fill1 = pay(
                        ref,
                        op,
                        high,
                        low,
                        up,
                        down,
                        int(plan[src, CAP]),
                        verified,
                        tick,
                        extra,
                    )
                    if weight:
                        lim2, fill2 = pay(
                            ref, op, high, low, up, down, altcap, verified, tick, extra
                        )
                    if weight == 1.0:
                        fill1 = 0.0
                    if fill1 or fill2:
                        if factor <= 0:
                            raise ValueError("无复权因子")
                        verify = int(
                            not verified
                            and ((fill1 and op < limit) or (fill2 and op < lim2))
                        )
                        if not weight:
                            used = cash * frac * fill1 / limit
                            paid = fill1
                        else:
                            n1 = (1.0 - weight) / limit if fill1 else 0.0
                            n2 = weight / lim2 if fill2 else 0.0
                            total = n1 * fill1 + n2 * fill2
                            used = cash * frac * total
                            paid = total / (n1 + n2)
                        cost = peak = paid * 0.01 * factor
                        units = used / cost
                        cash -= used
                        lot, ident = src, deal
                        due = origin = -1
                        reason = 0
                        active = seen = False
                        buy = 1
                        buys += 1
                pending = -1
            elif 0 <= due <= t or (due < 0 and family == 3 and active):
                if age < 2:
                    raise ValueError("禁止买入当日卖出")
                passive = int(due < 0)
                attempt = 0 if passive else t - due + 1
                if bounds:
                    ask = price(
                        family if active else 0,
                        bp,
                        wait,
                        step,
                        max(0, attempt - 1),
                        cost,
                        mark,
                        ref,
                        down,
                        up,
                    )
                    if ask > down:
                        offered = 1
                        attempts += 1
                        if not seen:
                            changed = 1
                            seen = True
                            affected += 1
                    if not cancel_s:
                        outprice = sell(q, ask, verified, tick, extra, mode == 6)
                if outprice > 0:
                    verify = int(not verified and op > ask)
                    sale = outprice * 0.01 * factor
                    cash += units * sale
                    gain = sale / cost - 1
                    side = int(ident < 0)
                    gross[side, size[side] % 12] = 1 + gain
                    size[side] += 1
                    won = int(gain > 1e-11)
                    wins += won
                    n += 1
                    sold = 1
                    lot = due = origin = -1
                    ident = family = bp = wait = condition = step = reason = 0
                    active = seen = False
                    mark = peak = cost = units = 0.0
                elif not passive:
                    deferred = 1
                    delays += 1
        value = 0.0
        if lot >= 0:
            mark = q[8]
            if not np.isfinite(mark) or mark <= 0:
                raise ValueError("持仓盯市缺失")
            peak = max(peak, mark)
            held += 1
            value = units * mark
            if due < 0:
                hold, trail = plan[lot, HOLD], plan[lot, TRAIL]
                if age >= hold:
                    why = 1
                elif trail > 0 and mark <= peak * (1.0 - trail * 0.01 + 1e-11):
                    why = 2
                active = family != 0 and gate(
                    condition, market[t], ident, age, hold, cost, peak, q
                )
                if why:
                    origin = oldsignal = t
                    due = t + 1 + lag
                    reason = why
                    if family == 3:
                        active = False
                    if family == 4 and active:
                        due += wait
                        affected += 1
                        attempts += 1
                        changed = 1
        nav = cash + value
        if cash < -1e-10 or nav <= 0 or not np.isfinite(nav):
            raise ValueError("资金校验不通过")
        peak_nav = max(peak_nav, nav)
        dd = 1 - nav / peak_nav
        ddmax = max(ddmax, dd)
        if lot < 0:
            p = plan[t]
            veto = int(p[VETO])
            if p[SID]:
                side = int(p[SID] < 0)
                mult = 1.0
                if int(p[WINDOW]) != 12:
                    raise ValueError("策略只支持 12 笔预算")
                if size[side] >= 12:
                    for h in range(size[side] - 12, size[side]):
                        mult *= gross[side, h % 12]
                frac = p[LOW] if mult < 1.0 - 1e-11 else p[NORMAL]
                if not 0 < frac <= 0.5:
                    raise ValueError("预算超出上限")
                pending = t
                order = 1
                orders += 1
        if keep:
            first = (
                nav,
                cash,
                dd,
                float(sold),
                float(won),
                gain,
                float(int(lot >= 0)),
                float(order),
                float(veto),
                frac if order else 0.0,
                float(buy),
                paid,
                float(why),
                limit,
                sale,
                float(deal),
                float(src),
                plan[t, SID] if order else 0.0,
                float(buy),
                float(deferred),
                units if lot >= 0 else 0.0,
                float(verify),
                ask,
                used,
                float(oldsignal),
            )
            other = (
                float(event),
                float(changed),
                float(flag),
                float(offered),
                float(attempt),
                float(passive),
                float(why0),
                float(age),
                op,
                high,
                low,
                close,
                ref,
                down,
                up,
                factor,
                matched,
                outprice,
                lim2,
                fill1,
                fill2,
                frac * weight if src == t - 1 else 0.0,
                weight,
                float(lag0),
                float(cond),
                oldmark,
                oldcost,
                oldpeak,
            )
            for j in range(25):
                log[t - lo, j] = first[j]
            for j in range(28):
                log[t - lo, 25 + j] = other[j]
    return nav, ddmax, n, wins, orders, buys, held, affected, attempts, delays, log


def simulate(
    x,
    rule=ZERO,
    start=20170101,
    end=20261231,
    mode="matched",
    p=None,
    m=None,
    changes=EMPTY,
):
    lo, hi = x.days.searchsorted([start, end + 1])
    a = np.atleast_2d(np.asarray(rule, dtype=np.int64))
    p = base(x) if p is None else p
    m = states(x) if m is None else m
    assert a.shape[1] == 5 and len(a) in (1, len(p))
    assert len(p) == len(x.days) == len(m) and 0 <= lo < hi
    assert len(changes) in (0, len(p)) and mode != "firstbar"
    z = run(x.days, x.bars, p, m, a, lo, hi, MODES.index(mode), True, changes)
    f = pd.DataFrame(z[-1], columns=LOG, index=x.days[lo:hi].astype(int)).rename_axis(
        "day"
    )
    assert (
        f.sold.sum() == z[2] and f.affected.sum() == z[7] and f.deferred.sum() == z[9]
    )
    return f


@njit(cache=True, parallel=True)
def batch(days, bars, p, m, rules, lo, hi, modes):
    out = np.zeros((len(rules), len(lo), len(modes), 10))
    for i in prange(len(rules)):
        for j in range(len(lo)):
            for k in range(len(modes)):
                z = run(
                    days,
                    bars,
                    p,
                    m,
                    rules[i : i + 1],
                    lo[j],
                    hi[j],
                    modes[k],
                    False,
                    EMPTY,
                )
                out[i, j, k, 0] = z[0]
                out[i, j, k, 1] = z[1]
                out[i, j, k, 2] = z[2]
                out[i, j, k, 3] = z[3]
                out[i, j, k, 4] = z[4]
                out[i, j, k, 5] = z[5]
                out[i, j, k, 6] = z[6]
                out[i, j, k, 7] = z[7]
                out[i, j, k, 8] = z[8]
                out[i, j, k, 9] = z[9]
    return out


def batches(x, p, m, rules, windows, modes):
    lo, hi = x.days.searchsorted(np.asarray(windows).T)
    assert np.all(lo < hi)
    codes = np.array([MODES.index(q) for q in modes])
    out = batch(x.days, x.bars, p, m, rules, lo, hi, codes)
    assert np.all(np.isfinite(out)) and np.all(out[..., 0] > 0)
    return out, hi - lo
