"""Pre-priced orders, settlement and censored labels. All raw prices are integer fen."""

from __future__ import annotations
from typing import NamedTuple
import numpy as np
from numba import njit, prange


class Quotes(NamedTuple):
    op: np.ndarray
    low: np.ndarray
    high: np.ndarray
    ref: np.ndarray
    ceil: np.ndarray
    floor: np.ndarray
    allowed: np.ndarray
    sale: np.ndarray
    opened: np.ndarray
    mark: np.ndarray
    factor: np.ndarray
    valid: np.ndarray
    auction: np.ndarray
    exact: int


def quotes(a):
    return Quotes(
        a.open,
        a.low,
        a.high,
        a.ref,
        a.ceil,
        a.floor,
        a.allowed,
        a.sale,
        a.opening,
        a.mark,
        a.factor,
        getattr(a, "executable", a.valid),
        a.auction,
        int(a.days.searchsorted(getattr(a, "auction_start", "20250116"))),
    )


# mode 0: whole session through bid. 1: day touch. 2: auction only. 3: historical auction inclusive.
# 4: pay the full limit in a price-improvement stress. 5: require recent match / fall back to bid.
# 6: one adverse tick on both sides subject to the order limit and daily price band.
# mode 7: auction only at a confirmed print where available. 8: delayed sell. 9: never assume sale at floor.
# Modes are execution scenarios. They never alter the closing-date ranks.
DAY, TOUCH, OPEN, OLD_OPEN, LIMIT, CHECK, TICK, EXACT_OPEN, DELAY, DEFER_FLOOR = range(10)
# RANGE bounds unconfirmed auctions by the worst in-range print respecting our limit.
# ADVERSE applies that bound to all orders. Neither case changes the submitted order.
RANGE, ADVERSE = 10, 11
# The following additional scenarios retain the same missing-opening policy as RANGE.
RANGE_TICK, RANGE_DELAY, RANGE_TOUCH, RANGE_DEFER = 12, 13, 14, 15


@njit(cache=True)
def unsupported(q, t, j, mode):
    return mode == ADVERSE or (
        mode in (RANGE, RANGE_TICK, RANGE_DELAY, RANGE_TOUCH, RANGE_DEFER)
        and t >= q.exact
        and not q.auction[t, j]
    )


SIZING = "reserve-at-limit-v2"


@njit(cache=True)
def bid(ref, lo, hi, cap):
    if ref <= 0 or lo <= 0 or hi <= lo or hi >= 9999900 or ref <= lo or ref >= hi:
        return 0
    # Highest tick strictly below the signal's cap. An exact cap at 0 excludes a flat open.
    p = min((np.int64(ref) * (10000 + cap) - 1) // 10000, hi - 1)
    return p if p >= lo else 0


@njit(cache=True)
def purchase(q, t, j, cap, mode):
    if not q.allowed[t, j]:
        return 0
    op = q.op[t, j]
    low = q.low[t, j]
    ref = q.ref[t, j]
    lo = q.floor[t, j]
    hi = q.ceil[t, j]
    limit = bid(ref, lo, hi, cap)
    if limit < lo or limit <= 0 or op < lo or op > hi or low <= 0 or q.factor[t, j] <= 0:
        return 0
    if mode == OPEN or mode == OLD_OPEN or mode == EXACT_OPEN:
        if op > limit or (mode != OLD_OPEN and op == limit):
            return 0
        if mode == EXACT_OPEN and t >= q.exact and not q.auction[t, j]:
            return 0
        return op
    if low > limit or (low == limit and mode not in (TOUCH, RANGE_TOUCH)):
        return 0
    if unsupported(q, t, j, mode):
        return min(limit, q.high[t, j])
    if mode == LIMIT or (mode == CHECK and t >= q.exact and not q.auction[t, j]):
        return limit
    if mode in (TICK, RANGE_TICK):
        return min(op + 1, limit)
    return min(op, limit)


@njit(cache=True)
def sale_value(q, t, j, mode):
    # Negative means no exit. Zero is a possible liquidation at a total loss.
    if q.sale[t, j]:
        px = q.opened[t, j]
        if q.op[t, j] > 0 and q.low[t, j] > 0 and unsupported(q, t, j, mode):
            return max(q.floor[t, j], q.low[t, j]) * 0.01 * q.factor[t, j]
        if mode in (TICK, RANGE_TICK) and q.op[t, j] > 0 and q.floor[t, j] > 0:
            return max(q.floor[t, j], q.op[t, j] - 1) * 0.01 * q.factor[t, j]
        if mode in (CHECK, EXACT_OPEN) and t >= q.exact and q.op[t, j] > 0 and not q.auction[t, j]:
            if mode == EXACT_OPEN:
                return -1.0
            return min(px, q.floor[t, j] * 0.01 * q.factor[t, j])
        return px if np.isfinite(px) else -1.0
    if (
        mode not in (OLD_OPEN, OPEN, EXACT_OPEN, DEFER_FLOOR, RANGE_DEFER)
        and q.valid[t, j]
        and q.floor[t, j] > 0
        and q.op[t, j] == q.floor[t, j]
        and q.high[t, j] > q.floor[t, j]
    ):
        return q.floor[t, j] * 0.01 * q.factor[t, j]
    return -1.0


@njit(cache=True)
def exit_reason(age, px, cost, high, hold, trail, profit, stop):
    if age >= hold:
        return 1
    if trail > 0 and px <= high * (1.0 - trail / 100.0 + 1.0e-11):
        return 2
    if profit > 0 and px >= cost * (1.0 + profit / 100.0 - 1.0e-11):
        return 3
    if stop > 0 and px <= cost * (1.0 - stop / 100.0 + 1.0e-11):
        return 4
    return 0


@njit(cache=True, parallel=True)
def forward(q, valid, cap, hold, mode=DAY):
    """T signal => T+1 possible purchase => first executable exit after hold. No terminal liquidation."""
    n, m = valid.shape
    y = np.full((n, m), np.nan, np.float32)
    matured = np.full((n, m), -1, np.int16)
    for j in prange(m):
        end = -1
        sell = -1.0
        for t in range(n - 1 - hold, 0, -1):
            target = t + hold
            v = sale_value(q, target, j, mode)
            if v >= 0:
                end = target
                sell = v
            if not valid[t - 1, j]:
                continue
            p = purchase(q, t, j, cap, mode)
            if p == 0:
                matured[t - 1, j] = t
                continue
            if end >= target:
                y[t - 1, j] = 100 * (sell / (p * 0.01 * q.factor[t, j]) - 1)
                matured[t - 1, j] = end
    return y, matured


# Configuration columns: ranking, market gate, number of slots, cap in bp, maximum age, trailing drawdown,
# take-profit, stop, execution scenario. Seats are reserved before prices are known.
SPEC = "rank gate k cap hold trail profit stop mode".split()
SUMMARY = "n w sent orders bought nav dd invested sumret sqret best worst duration cash_last".split()
S = {k: i for i, k in enumerate(SUMMARY)}
NS = len(SUMMARY)
YEAR_FIELDS = "logret dd n w active".split()
NY = len(YEAR_FIELDS)


@njit(cache=True)
def _path(q, picks, gates, params, years, ny, begin, end, save):
    rank, gate, k, cap, hold, trail, profit, stop, mode = params
    stats = np.zeros(NS + ny * NY, np.float64)
    logs = np.zeros((end - begin if save else 0, 8), np.float64)
    trades = np.zeros(((end - begin + 1) * k if save else 0, 13), np.float64)
    symbol = np.full(k, -1, np.int32)
    qty = np.zeros(k)
    high = np.zeros(k)
    basis = np.zeros(k)
    due = np.zeros(k, np.int32)
    slot = np.zeros(k, np.int32)
    entered = 0
    pending = -1
    held = 0
    cash = nav = peak = annual_peak = 1.0
    year = -1
    closed = won = signals = orders = fills = 0
    dd = 0.0
    for t in range(begin, end):
        if years[t] != year:
            year = years[t]
            annual_peak = nav
        offset = NS + year * NY
        if pending >= 0:
            # A new batch may use only cash visible on the signal close, never this morning's sales.
            budget = cash / k
            for z in range(k):
                j = picks[rank, pending, z]
                if j < 0:
                    continue
                if save:
                    trades[orders, 0] = pending
                    trades[orders, 1] = t
                    trades[orders, 2] = j
                    trades[orders, 3] = z
                    trades[orders, 4] = bid(q.ref[t, j], q.floor[t, j], q.ceil[t, j], cap)
                    trades[orders, 5] = q.op[t, j]
                    trades[orders, 6] = q.low[t, j]
                    trades[orders, 12] = budget
                slot[z] = orders
                orders += 1
                px = purchase(q, t, j, cap, mode)
                if px:
                    basis[z] = px * 0.01 * q.factor[t, j]
                    high[z] = basis[z]
                    # The share count is fixed when the order is placed. Price improvement
                    # releases the unused reservation as cash, never additional shares.
                    limit = bid(q.ref[t, j], q.floor[t, j], q.ceil[t, j], cap)
                    qty[z] = budget / (limit * 0.01 * q.factor[t, j])
                    cash -= budget * px / limit
                    symbol[z] = j
                    due[z] = 0
                    entered = t
                    held += 1
                    fills += 1
                    if save:
                        trades[slot[z], 7] = px
            pending = -1
        value = 0.0
        if held:
            age = t - entered + 1
            for z in range(k):
                j = symbol[z]
                if j < 0:
                    continue
                if due[z] > 0 and t >= due[z]:
                    v = sale_value(q, t, j, mode)
                    if v >= 0:
                        pnl = v / basis[z] - 1.0
                        cash += v * qty[z]
                        closed += 1
                        stats[offset + 2] += 1
                        if pnl > 1e-11:
                            won += 1
                            stats[offset + 3] += 1
                        stats[8] += pnl
                        stats[9] += pnl * pnl
                        stats[10] = max(stats[10], pnl)
                        stats[11] = min(stats[11], pnl)
                        stats[12] += age - 1
                        if save:
                            trades[slot[z], 10] = t
                            trades[slot[z], 11] = pnl
                        held -= 1
                        symbol[z] = -1
                        continue
                mark = q.mark[t, j]
                if not np.isfinite(mark) or mark < 0:
                    raise ValueError("unpriced open position")
                value += mark * qty[z]
                high[z] = max(high[z], mark)
                if due[z] == 0:
                    reason = exit_reason(age, mark, basis[z], high[z], hold, trail, profit, stop)
                    if reason:
                        due[z] = t + 1 + int(mode in (DELAY, RANGE_DELAY))
                        if save:
                            trades[slot[z], 8] = t
                            trades[slot[z], 9] = reason
        previous = nav
        nav = max(0.0, cash + value)
        peak = max(peak, nav)
        annual_peak = max(annual_peak, nav)
        dd = max(dd, 1 - nav / peak)
        stats[offset] += np.log(max(nav, 1.0e-15) / max(previous, 1.0e-15))
        stats[offset + 1] = max(stats[offset + 1], 1 - nav / max(annual_peak, 1.0e-15))
        if held:
            stats[7] += value / max(nav, 1.0e-15)
            stats[offset + 4] += 1
        if not held and cash > 1.0e-12 and gates[gate, t] and picks[rank, t, 0] >= 0:
            pending = t
            signals += 1
        if save:
            idx = t - begin
            logs[idx, 0] = nav
            logs[idx, 1] = cash
            logs[idx, 2] = held
            logs[idx, 3] = closed
            logs[idx, 4] = won
            logs[idx, 5] = pending
            logs[idx, 6] = fills
            logs[idx, 7] = 1 - nav / peak
    stats[0] = closed
    stats[1] = won
    stats[2] = signals
    stats[3] = orders
    stats[4] = fills
    stats[5] = nav
    stats[6] = dd
    stats[13] = cash
    return stats, logs, trades[:orders]


@njit(cache=True, parallel=True)
def grid(q, picks, gates, rows, years, ny, begin, end):
    results = np.empty((len(rows), NS + NY * ny))
    for i in prange(len(rows)):
        s, _, _ = _path(q, picks, gates, rows[i], years, ny, begin, end, False)
        results[i] = s
    return results


def period(a, start, stop):
    lo = int(a.days.searchsorted(start))
    hi = int(a.days.searchsorted(stop, "right"))
    assert 0 <= lo < hi <= len(a.days)
    y = np.array([int(d[:4]) for d in a.days], dtype=np.int32)
    ny = int(y[hi - 1] - y[lo] + 1)
    return y - y[lo], ny, lo, hi


def simulate(a, picks, gates, params, start="20200101", stop="20231231", log=False):
    p = np.asarray(picks, dtype=np.int16)
    g = np.asarray(gates, dtype=bool)
    rows = np.atleast_2d(np.array(params, dtype=np.int32))
    assert p.ndim == 3 and p.shape[1] == g.shape[1] == a.n
    assert rows.shape[1] == len(SPEC) and rows[:, 0].min() >= 0 and rows[:, 0].max() < len(p)
    assert rows[:, 1].min() >= 0 and rows[:, 1].max() < len(g)
    assert 1 <= rows[:, 2].min() and rows[:, 2].max() <= p.shape[2] and rows[:, 4].min() >= 1
    args = period(a, start, stop)
    if log:
        assert len(rows) == 1
        return _path(quotes(a), p, g, rows[0], *args, True)
    return grid(quotes(a), p, g, rows, *args)
