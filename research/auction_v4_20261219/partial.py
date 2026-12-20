"""前向处理提前减仓与最终卖出。每个条件在当天收盘判断，待卖最早下一交易日执行。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange
from research.regime_v4_20261219.engine import quote
from research.regime_v4_20261219.panel import restore
from .account import pay, sell
from .config import states, base, read, HERE, filehash, DIRECT, MODES, MARKET

PIN = "08797e0ca72030cb7c5631dc984ad0f7253072d8c7877f7a1b345a4fb8682ad0"
PEER = (
    "peer_negative",
    "breadth_low",
    "weak_either",
    "weak_both",
    "weak3",
    "trend_lost",
    "lag",
    "lag2",
    "lag3",
    "lead3",
    "lead5",
    "lead_weak",
    "lag_weak",
    "both_down",
    "good_alone",
    "poor_alone",
    "still_good",
    "correlation",
    "cold_leader",
    "bad_group",
    "fail_return",
    "fade",
    "poor_position",
    "weak3_both",
)
STOCK = (
    "profit",
    "profit3",
    "profit5",
    "profit8",
    "profit10",
    "profit15",
    "below",
    "below2",
    "below3",
    "below5",
    "draw1",
    "draw2",
    "draw3",
    "draw5",
    "fell",
    "fell2",
    "body_low",
    "below_ma",
    "weak_close",
    "strong",
    "strong_close",
    "ma10",
    "range7",
)
CONDITIONS = (
    "all",
    *PEER,
    *STOCK,
    *["up_" + k for k in MARKET],
    *["down_" + k for k in MARKET],
)
BASE = np.array([0, 0, 0, 0])
COLUMNS = "nav cash drawdown sold win gain held order veto fraction bought deferred verify sid src price bid early_px final_px trigger trim early_signal used units mark split_pending early_cash".split()
EMPTY = np.zeros((0, 3))


def samples(early=False, until=None, panel=None):
    assert filehash(HERE / "PARTIAL_PLAN.md") == PIN
    x = read(early, until)
    p = base(x)
    raw = restore(early) if panel is None else panel
    np.testing.assert_array_equal(x.days, raw.days[: len(x.days)])
    symbols = {code: i for i, code in enumerate(raw.codes)}
    # 切片列不包含任何日后的价格。第 i 条指令在实际持有第 h 天收盘才读取 [i,h]。
    cols = [0, 1, 5, 6, 12, 25, 28, 29, 33]
    f = np.full((len(p), 7, len(cols)), np.nan)
    for t in np.flatnonzero(p[:, 0]):
        j = symbols[x.stocks[abs(int(p[t, 0]))]]
        stop = min(len(x.days), t + 7)
        f[t, : stop - t] = raw.f[t:stop, j][:, cols]
    return x, p, f, states(x)


def choices():
    return np.array(
        [(0, 0, 0, 0)]
        + [
            (k, age, branch, w)
            for k in range(len(CONDITIONS))
            for age in (1, 2, 3)
            for branch in (0, 1, 2)
            for w in (25, 50, 75, 100)
        ],
        np.int64,
    )


def family(r):
    k = int(r[0])
    return (
        "peer"
        if 0 < k <= len(PEER)
        else "stock"
        if k <= len(PEER) + len(STOCK)
        else "market"
    )


@njit(cache=True)
def test(k, features, m, bar, entry, close, peak):
    if k == 0:
        return True
    today, three, body, place, ma, rho, peer, near, breadth = features
    if k <= 24:
        if not np.isfinite(peer) or not np.isfinite(breadth):
            return False
        weak = peer < 0 or breadth < 0.5
        if k == 1:
            return peer < 0
        if k == 2:
            return breadth < 0.5
        if k == 3:
            return weak
        if k == 4:
            return peer < 0 and breadth < 0.5
        if k == 5:
            return near < 0
        if k == 6:
            return near < 0 and peer < 0
        if k == 7:
            return today < peer
        if k == 8:
            return today < peer - 2
        if k == 9:
            return today < peer - 3
        if k == 10:
            return today > peer + 3
        if k == 11:
            return today > peer + 5
        if k == 12:
            return weak and today > peer
        if k == 13:
            return weak and today < peer
        if k == 14:
            return peer < 0 and today < 0
        if k == 15:
            return peer < 0 and today > 0
        if k == 16:
            return peer > 0 and today < 0
        if k == 17:
            return peer > 0 and breadth >= 0.5
        if k == 18:
            return rho < 0.5
        if k == 19:
            return weak and today > 0
        if k == 20:
            return peer < -1
        if k == 21:
            return three < near
        if k == 22:
            return weak and body < 0
        if k == 23:
            return weak and place < 0.5
        return weak and near < 0
    k -= 25
    if k < 23:
        if k < 6:
            return close > entry * (1 + (0, 3, 5, 8, 10, 15)[k] * 0.01 + 1.0e-11)
        if k < 10:
            return close < entry * (1 - (0, 2, 3, 5)[k - 6] * 0.01 - 1.0e-11)
        if k < 14:
            return close <= peak * (1 - (1, 2, 3, 5)[k - 10] * 0.01 + 1.0e-11)
        if k == 14:
            return today < 0
        if k == 15:
            return today < -2
        if k == 16:
            return body < 0
        if k == 17:
            return ma < 0
        if k == 18:
            return place < 0.35
        if k == 19:
            return today > 3
        if k == 20:
            return place > 0.8
        if k == 21:
            return ma > 10
        return bar[0] > 0 and (bar[2] - bar[3]) * 100 >= 7 * bar[0]
    k -= 23
    v = m[k % 17]
    return np.isfinite(v) and (v >= 0 if k < 17 else v < 0)


@njit(cache=True)
def account(days, bars, p, f, m, lo, hi, policy, mode, shock):
    condition, min_age, branch, percentage = policy
    data = np.zeros((hi - lo, 27))
    due = early = lot = order_day = -1
    size = np.zeros(2, np.int64)
    history = np.ones((2, 12))
    peak = cash = 1.0
    units = cost = high = weight = first_cash = paid = 0.0
    symbol = 0
    done = False
    delay = int(mode == 4)
    ticks = int(mode in (3, 8))
    margin = int(mode == 5)
    for t in range(lo, hi):
        day = days[t]
        leg = symbol
        src = lot
        px = bid = paid_one = paid_all = used = gain = marked = 0.0
        bought = sold = split = defer = verify = winner = order = veto = trigger = (
            event
        ) = 0
        if order_day >= 0 or lot >= 0:
            if order_day >= 0:
                if lot >= 0 or t != order_day + 1:
                    raise ValueError("订单承接")
                src = order_day
                leg = int(p[src, 0])
            q = quote(bars, leg, t - src, day)
            ref, op, top, low, up, down, fac = q[0], q[1], q[2], q[3], q[5], q[6], q[7]
            valid = 0 < down < ref < up < 9999900
            proof = mode == 1 or (
                mode != 7 and q[12] and (mode not in (2, 8) or day >= DIRECT)
            )
            if order_day >= 0:
                if valid and q[9]:
                    bid, px = pay(
                        ref,
                        op,
                        top,
                        low,
                        up,
                        down,
                        int(p[src, 1]),
                        proof,
                        ticks,
                        margin,
                    )
                    if len(shock) and shock[t, 0]:
                        px = 0.0
                    if px > 0:
                        bought = 1
                        verify = int(not proof and op < bid)
                        lot = src
                        symbol = leg
                        high = cost = px * 0.01 * fac
                        paid = used = cash * weight * px / bid
                        cash -= used
                        units = used / cost
                        due = early = -1
                        done = False
                        first_cash = 0.0
                order_day = -1
            else:
                final = due >= 0 and t >= due
                partial = early >= 0 and t >= early
                if final or partial:
                    if t <= lot + 1 or (partial and done):
                        raise ValueError("T+1 或分批重复")
                    fill = (
                        sell(q, down, proof, ticks, margin, mode == 6) if valid else 0.0
                    )
                    if len(shock) and (shock[t, 2] or (not final and shock[t, 1])):
                        fill = 0.0
                    if not fill:
                        defer = 1
                    else:
                        verify = int(not proof and op > down)
                        value = fill * 0.01 * fac
                        if final or percentage == 100:
                            paid_all = fill
                            proceeds = units * value
                            cash += proceeds
                            gain = (first_cash + proceeds) / paid - 1
                            side = int(symbol < 0)
                            history[side, size[side] % 12] = 1 + gain
                            size[side] += 1
                            sold = 1
                            winner = int(gain > 1.0e-11)
                            lot = due = early = -1
                            units = 0.0
                            symbol = 0
                        else:
                            paid_one = fill
                            part = units * percentage * 0.01
                            units -= part
                            first_cash = part * value
                            cash += first_cash
                            done = True
                            split = 1
                            early = -1
        if lot >= 0:
            age = t - lot
            marked = q[8]
            if marked <= 0 or not np.isfinite(marked):
                raise ValueError("缺少持仓收盘估值")
            high = max(high, marked)
            if due < 0:
                if age >= p[lot, 2]:
                    trigger = 1
                elif p[lot, 3] > 0 and marked <= high * (
                    1.0 - p[lot, 3] * 0.01 + 1.0e-11
                ):
                    trigger = 2
                if trigger:
                    due = t + 1 + delay
                    early = -1
                elif (
                    percentage > 0
                    and not done
                    and early < 0
                    and age >= min_age
                    and (
                        branch == 0
                        or (branch == 1 and symbol > 0)
                        or (branch == 2 and symbol < 0)
                    )
                    and q[1] > 0
                    and test(condition, f[lot, age], m[t], q, cost, marked, high)
                ):
                    early = t + 1 + delay
                    event = 1
        nav = cash + units * marked
        if not (np.isfinite(nav) and nav > 0 and cash >= -1.0e-10 and units >= 0):
            raise ValueError("持仓资金")
        peak = max(peak, nav)
        if lot < 0:
            veto = int(p[t, 9])
            if p[t, 0] != 0:
                side = int(p[t, 0] < 0)
                product = 1.0
                if size[side] >= 12:
                    for j in range(size[side] - 12, size[side]):
                        product *= history[side, j % 12]
                weight = p[t, 6] if product < 1.0 - 1.0e-11 else p[t, 5]
                order = 1
                order_day = t
        row = (
            nav,
            cash,
            1 - nav / peak,
            float(sold),
            float(winner),
            gain,
            float(int(lot >= 0)),
            float(order),
            float(veto),
            weight if order else 0.0,
            float(bought),
            float(defer),
            float(verify),
            float(leg),
            float(src),
            px,
            bid,
            paid_one,
            paid_all,
            float(trigger),
            float(split),
            float(event),
            used,
            units,
            marked,
            float(int(early >= 0)),
            first_cash if lot >= 0 or sold else 0.0,
        )
        for j in range(27):
            data[t - lo, j] = row[j]
    return data


def frame(bundle, start, policy=BASE, mode="matched", stop=20270101, shock=EMPTY):
    x, p, f, m = bundle
    lo, hi = x.days.searchsorted((start, stop))
    assert lo < hi and mode != "firstbar" and len(shock) in (0, len(p))
    t = account(
        x.days, x.bars, p, f, m, lo, hi, np.asarray(policy), MODES.index(mode), shock
    )
    return pd.DataFrame(t, index=x.days[lo:hi], columns=COLUMNS).rename_axis("day")


@njit(cache=True, parallel=True)
def batch(days, bars, p, f, m, starts, policies, modes):
    out = np.zeros((len(policies), len(starts), len(modes), 8))
    for i in prange(len(policies)):
        for j in range(len(starts)):
            for lmode in range(len(modes)):
                y = account(
                    days,
                    bars,
                    p,
                    f,
                    m,
                    starts[j],
                    len(days),
                    policies[i],
                    modes[lmode],
                    EMPTY,
                )
                nav = y[-1, 0]
                dd = y[:, 2].max()
                n = y[:, 3].sum()
                w = y[:, 4].sum()
                score = (
                    242 * np.log(nav) / len(y)
                    + 0.65 * ((w + 5) / (n + 10) - 0.5)
                    - 0.8 * dd
                )
                out[i, j, lmode, 0] = nav
                out[i, j, lmode, 1] = dd
                out[i, j, lmode, 2] = n
                out[i, j, lmode, 3] = w
                out[i, j, lmode, 4] = score
                out[i, j, lmode, 5] = y[:, 21].sum()
                out[i, j, lmode, 6] = y[:, 20].sum()
                out[i, j, lmode, 7] = y[:, 11].sum()
    return out
