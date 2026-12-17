"""Staggered cohorts with pre-funded orders and no simultaneous buy and sell of the same stock."""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from . import execution as ex

# Per-day instructions: rank, gate, order count, entry cap, hold, trail, profit, stop,
# number of cash allocations, target gross portfolio share in basis points.
# A value of zero allocations selects the original flat-only account.
COUNT = 10


@njit(cache=True)
def offer(ref, lower, upper, cost, prior, day, exit_config):
    """Starting at the first eligible selling session. The reference is known before trading."""
    kind, offset, wait, step = exit_config
    if not kind or day >= wait or ref <= 0 or lower <= 0 or upper <= lower or upper >= 9999900:
        return lower
    ratio = 1.0
    if kind == 2 and prior > 0:
        ratio = cost / prior
    raw = ref * ratio * (10000 + offset - day * step) / 10000
    return min(upper - 1, max(lower, int(np.ceil(raw - 1.0e-8))))


@njit(cache=True)
def exit_fill(q, t, j, cost, due, exit_config, mode):
    if exit_config[0] == 0 or t - due >= exit_config[2] or q.op[t, j] <= 0:
        return ex.sale_value(q, t, j, mode)
    op = q.op[t, j]
    floor = q.floor[t, j]
    if mode in (ex.DEFER_FLOOR, ex.RANGE_DEFER) and op == floor:
        return -1.0
    if not q.sale[t, j] and not (q.valid[t, j] and op == floor and q.high[t, j] > floor):
        return -1.0
    ask = offer(q.ref[t, j], floor, q.ceil[t, j], cost, q.mark[t - 1, j], t - due, exit_config)
    if ask <= floor:
        return ex.sale_value(q, t, j, mode)
    if mode in (ex.OLD_OPEN, ex.OPEN, ex.EXACT_OPEN):
        if op < ask or (op == ask and mode != ex.OLD_OPEN):
            return -1.0
        return ex.sale_value(q, t, j, mode)
    if q.high[t, j] < ask or (q.high[t, j] == ask and mode not in (ex.TOUCH, ex.RANGE_TOUCH)):
        return -1.0
    px = max(ask, op)
    if mode in (ex.TICK, ex.RANGE_TICK):
        px = max(ask, px - 1)
    if ex.unsupported(q, t, j, mode):
        px = max(ask, q.low[t, j])
    if mode == ex.CHECK and t >= q.exact and not q.auction[t, j]:
        px = ask
    return px * 0.01 * q.factor[t, j]


@njit(cache=True)
def _path(q, picks, gates, plans, years, ny, begin, end, mode, save, exit_config):
    kmax = picks.shape[2]
    m = q.op.shape[1]
    maxactive = min((end - begin) * kmax, m)
    logs = np.zeros((end - begin if save else 0, 8), np.float64)
    trades = np.zeros(((end - begin + 1) * kmax if save else 0, 13), np.float64)
    stats = np.zeros(ex.NS + ny * ex.NY)
    # A held code has exactly one lot, including during an unfilled sell order.
    stock = np.zeros(m, np.uint8)
    active = np.empty(maxactive, np.int32)
    entry = np.empty(m, np.int32)
    deadline = np.empty(m, np.int32)
    slot = np.empty(m, np.int32)
    basis = np.empty(m)
    size = np.empty(m)
    peak = np.empty(m)
    instructions = np.empty((m, 4), np.int32)
    n = orders = fills = sold = wins = 0
    pending = -1
    budget = 0.0
    cash = nav = high = annual_high = 1.0
    year = -1
    for t in range(begin, end):
        if years[t] != year:
            year = years[t]
            annual_high = nav
        year_ix = ex.NS + ex.NY * year
        if pending >= 0:
            rule, _, k, cap, h, trail, gain, loss, _, _ = plans[pending if len(plans) > 1 else 0]
            for z in range(k):
                j = picks[rule, pending, z]
                if j < 0 or stock[j]:
                    continue
                limit = ex.bid(q.ref[t, j], q.floor[t, j], q.ceil[t, j], cap)
                paid = ex.purchase(q, t, j, cap, mode)
                if save:
                    trades[orders, 0] = pending
                    trades[orders, 1] = t
                    trades[orders, 2] = j
                    trades[orders, 3] = z
                    trades[orders, 4] = limit
                    trades[orders, 5] = q.op[t, j]
                    trades[orders, 6] = q.low[t, j]
                    trades[orders, 7] = paid
                    trades[orders, 12] = budget
                if paid > 0:
                    traded = budget * paid / limit
                    basis[j] = paid * 0.01 * q.factor[t, j]
                    peak[j] = basis[j]
                    size[j] = traded / basis[j]
                    cash -= traded
                    entry[j] = t
                    deadline[j] = -1
                    active[n] = j
                    stock[j] = 1
                    slot[j] = orders
                    instructions[j, 0] = h
                    instructions[j, 1] = trail
                    instructions[j, 2] = gain
                    instructions[j, 3] = loss
                    fills += 1
                    n += 1
                orders += 1
            pending = -1
        new = 0
        value = 0.0
        for z in range(n):
            j = active[z]
            age = t - entry[j] + 1
            if 0 <= deadline[j] <= t:
                v = exit_fill(q, t, j, basis[j], deadline[j], exit_config, mode)
                if v >= 0:
                    pnl = v / basis[j] - 1.0
                    cash += v * size[j]
                    stock[j] = 0
                    sold += 1
                    stats[year_ix + 2] += 1
                    if pnl > 1.0e-11:
                        wins += 1
                        stats[year_ix + 3] += 1
                    stats[8] += pnl
                    stats[9] += pnl * pnl
                    stats[10] = max(stats[10], pnl)
                    stats[11] = min(stats[11], pnl)
                    stats[12] += age - 1
                    if save:
                        trades[slot[j], 10] = t
                        trades[slot[j], 11] = pnl
                    continue
            px = q.mark[t, j]
            if not np.isfinite(px) or px < 0:
                raise ValueError("missing mark")
            value += size[j] * px
            active[new] = j
            new += 1
            peak[j] = max(peak[j], px)
            if deadline[j] < 0:
                h, trail, gain, loss = instructions[j]
                reason = ex.exit_reason(age, px, basis[j], peak[j], h, trail, gain, loss)
                if reason:
                    deadline[j] = t + 1 + int(mode in (ex.DELAY, ex.RANGE_DELAY))
                    if save:
                        trades[slot[j], 8] = t
                        trades[slot[j], 9] = reason
        n = new
        prev = nav
        nav = max(0.0, cash + value)
        high = max(high, nav)
        annual_high = max(annual_high, nav)
        dd = 1 - nav / high
        stats[6] = max(stats[6], dd)
        stats[year_ix] += np.log(max(nav, 1.0e-15) / max(prev, 1.0e-15))
        stats[year_ix + 1] = max(stats[year_ix + 1], 1 - nav / max(annual_high, 1.0e-15))
        if n:
            stats[7] += value / max(nav, 1.0e-15)
            stats[year_ix + 4] += 1
        r, g, k, cap, h, trail, gain, loss, slices, fraction = plans[t if len(plans) > 1 else 0]
        if (slices or n == 0) and cash > 1.0e-12 and fraction and gates[g, t]:
            target = nav * fraction / 10000
            available = min(cash, target / max(1, slices), max(0.0, target - value))
            if available > max(1e-12, nav * 0.0001):
                for z in range(k):
                    j = picks[r, t, z]
                    if j >= 0 and not stock[j]:
                        budget = available / k
                        pending = t
                        stats[2] += 1
                        break
        if save:
            row = logs[t - begin]
            row[0] = nav
            row[1] = cash
            row[2] = n
            row[3] = sold
            row[4] = wins
            row[5] = pending
            row[6] = fills
            row[7] = dd
    stats[0] = sold
    stats[1] = wins
    stats[3] = orders
    stats[4] = fills
    stats[5] = nav
    stats[13] = cash
    return stats, logs, trades[:orders]


@njit(cache=True, parallel=True)
def _grid(q, picks, gates, plans, years, ny, begin, end, mode, exits):
    out = np.empty((len(plans), ex.NS + ny * ex.NY))
    for i in prange(len(plans)):
        out[i] = _path(q, picks, gates, plans[i], years, ny, begin, end, mode, False, exits[i])[0]
    return out


def run(a, picks, gates, plans, start="20200101", stop="20231231", mode=ex.DAY, log=False, exits=None):
    p = np.asarray(picks, dtype=np.int16)
    g = np.asarray(gates, dtype=np.bool_)
    rows = np.asarray(plans, dtype=np.int32)
    if rows.ndim == 1:
        rows = rows[None, None, :]
    if rows.ndim == 2:
        rows = rows[:, None, :]
    assert rows.ndim == 3 and rows.shape[2] == COUNT and rows.shape[1] in (1, a.n)
    assert p.ndim == 3 and p.shape[1] == g.shape[1] == a.n
    assert rows[:, :, 0].min() >= 0 and rows[:, :, 0].max() < len(p)
    assert rows[:, :, 1].min() >= 0 and rows[:, :, 1].max() < len(g)
    assert 1 <= rows[:, :, 2].min() and rows[:, :, 2].max() <= p.shape[2] and rows[:, :, 4].min() >= 1
    assert 0 <= rows[:, :, 9].min() and rows[:, :, 9].max() <= 10000 and rows[:, :, 8].min() >= 0
    ask = (
        np.zeros((len(rows), 4), np.int32)
        if exits is None
        else np.atleast_2d(np.asarray(exits, np.int32))
    )
    if len(ask) == 1 and len(rows) > 1:
        ask = np.repeat(ask, len(rows), axis=0)
    assert (
        ask.shape == (len(rows), 4)
        and 0 <= ask[:, 0].min()
        and ask[:, 0].max() <= 2
        and ask[:, 2].min() >= 0
    )
    args = ex.period(a, start, stop)
    if log:
        assert len(rows) == 1
        return _path(ex.quotes(a), p, g, rows[0], *args, mode, True, ask[0])
    return _grid(ex.quotes(a), p, g, rows, *args, mode, ask)
