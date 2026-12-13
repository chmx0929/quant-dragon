"""独立现金账户的网格回放。买入计划和卖单收盘后确定，开盘不看当日高低收或成交额。"""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from .common import AGE, ENTRY, EXPIRY, LIMIT

FIELDS = (
    "total",
    "cagr",
    "dd",
    "closed",
    "wins",
    "entry_days",
    "positive_years",
    "worst_year",
    "ex_best",
    "open",
    "open_wins",
    "writeoffs",
    "exposure",
    "blocked_buys",
    "blocked_sells",
    "mean_trade",
    "avg_hold",
    "max_day",
    "min_day",
    "realized",
    "unrealized",
)
PARAM = (
    "role",
    "age",
    "entry",
    "rank",
    "market",
    "day",
    "limit",
    "cool",
    "slots",
    "exit",
)
TRACE = (
    "nav",
    "cash",
    "positions",
    "orders",
    "sells_pending",
    "buys",
    "sells",
    "marked",
    "blocked_buys",
    "blocked_sells",
)
REASONS = (
    "mark",
    "expiry",
    "eligibility",
    "ma5",
    "target",
    "stop",
    "trailing",
    "sector",
    "writeoff",
    "wave",
)
TRADES = (
    "candidate",
    "entry",
    "exit",
    "reason",
    "spent",
    "value",
    "age",
    "exit_signal",
    "nav_before",
    "quantity",
)


def bars(p):
    """每只股票的交易引擎输入。首列为可卖复权开盘，末三列为各限价下实际预算使用比例。"""
    n, m = p.close.shape
    z = np.zeros((n, m, 11), float)
    z[:, :, 0] = np.where(p.sell, p.aopen, 0.0)
    z[:, :, 1] = p.aopen
    z[:, :, 2] = p.mark
    z[:, :, 3] = np.where(p.delisted, -1, p.valid)
    z[:, :, 4] = p.adj
    z[:, :, 5] = p.ma5
    z[:, :, 6] = p.open
    z[:, :, 7] = p.ceiling
    for k in range(len(LIMIT)):
        cap = p.ceiling
        if k:
            # 只使用开盘前已知的官方参考昨收和涨跌停价。委托上限向下取整到分。
            cap = np.minimum(
                cap, np.floor(p.pre_close * (102 if k == 1 else 100) + 1e-8) / 100
            )
        fill = p.buy & (p.open < cap - 1e-8)
        z[:, :, 8 + k] = np.where(fill, p.open / cap, 0.0)
    return z


def segments(index):
    return np.cumsum(~np.isfinite(index), axis=0, dtype=np.int32)


@njit(cache=True)
def _exit(mode, held, valid, close, ma, buy_px, peak, sector, base, continuous):
    if not valid:
        return 2
    if EXPIRY[mode] > 0 and held + 1 >= EXPIRY[mode]:
        return 1
    if mode == 6 and close < ma - 1e-10:
        return 3
    if mode in (7, 14):
        if close >= buy_px * (1.07 if mode == 7 else 1.15) - 1e-10:
            return 4
        if close <= buy_px * (0.95 if mode == 7 else 0.92) + 1e-10:
            return 5
    if mode == 13 and close <= peak * 0.92 + 1e-10:
        return 6
    if (
        mode in (15, 16)
        and continuous
        and sector >= base * (1.10 if mode == 15 else 1.15) - 1e-12
    ):
        return 7
    return 0


@njit(cache=True)
def simulate(
    prm,
    left,
    stop,
    years,
    weekdays,
    gates,
    z,
    sec,
    segment,
    rows,
    ptr,
    order,
    n_age,
    n_entry,
    annual_length,
    trace,
    trades,
    wave=None,
):
    """left 开始时空仓，stop 不含。成交和未结均计入净值，已结交易另计胜率。"""
    key = (prm[0] * n_age + prm[1]) * n_entry + prm[2]
    rank, market, weekday, limit, cool, slots, mode = (
        prm[3],
        prm[4],
        prm[5],
        prm[6],
        prm[7],
        prm[8],
        prm[9],
    )
    keep = len(trace) > 0
    held = np.full(slots, -1, np.int32)
    group = np.full(slots, -1, np.int32)
    entry = np.zeros(slots, np.int32)
    peak = np.zeros(slots)
    basis = np.zeros(slots)
    capital = np.zeros(slots)
    pending = np.zeros(slots, np.int32)
    exit_at = np.zeros(slots, np.int32)
    planned = np.zeros(slots, np.int32)
    log_id = np.zeros(slots, np.int32)
    next_ok = np.zeros(z.shape[1], np.int32)
    ts = np.zeros(stop, np.uint8)
    nav = high = year_start = cash = 1.0
    exposure = dd = budget = gain = best = worst = trade_sum = 0.0
    closed = wins = dates = positive = planned_n = failed = sell_fail = writes = (
        age_sum
    ) = 0
    nlog = 0
    worst_year = 1e12
    for d in range(left, stop):
        bought = sold = cancel = delayed = 0
        # 卖单未成交时保留最早的委托原因和日期，不重复形成新卖单。
        for i in range(slots):
            j = held[i]
            if j < 0:
                continue
            out = pending[i]
            if z[d, j, 3] < 0:
                out = 8
                writes += 1
                value = 0.0
            elif out:
                if z[d, j, 0] <= 0:
                    sell_fail += 1
                    delayed += 1
                    continue
                value = capital[i] * z[d, j, 0] / basis[i]
            else:
                continue
            cash += value
            gain += value - capital[i]
            ret = value / capital[i] - 1.0
            trade_sum += ret
            wins += int(ret > 1e-10)
            closed += 1
            age_sum += d - entry[i]
            if ts[entry[i]] == 0:
                ts[entry[i]] = 1
                dates += 1
            if cool == 1:
                next_ok[j] = d + 20
            if keep:
                ix = log_id[i]
                trades[ix, 2] = d
                trades[ix, 3] = out
                trades[ix, 5] = value
                trades[ix, 6] = d - entry[i]
                trades[ix, 7] = exit_at[i] if pending[i] else -1
            held[i] = group[i] = -1
            pending[i] = 0
            sold += 1
        # 预算在前一收盘冻结，卖出成功也不能改变已有委托。
        for k in range(planned_n):
            rid = planned[k]
            j = rows[rid, 1]
            used = z[d, j, 8 + limit]
            if used <= 0:
                failed += 1
                cancel += 1
                continue
            i = 0
            while i < slots and held[i] != -1:
                i += 1
            if i == slots:
                raise ValueError("超额下单")
            held[i] = j
            group[i] = rows[rid, 2]
            entry[i] = d
            peak[i] = basis[i] = z[d, j, 1]
            capital[i] = budget * used
            cash -= capital[i]
            if cool == 2:
                next_ok[j] = stop + 1
            if keep:
                log_id[i] = nlog
                trades[nlog, 0] = rid
                trades[nlog, 1] = d
                trades[nlog, 2] = -1
                trades[nlog, 3] = 0
                trades[nlog, 4] = capital[i]
                trades[nlog, 7] = -1
                trades[nlog, 8] = nav
                trades[nlog, 9] = capital[i] / z[d, j, 6]
                nlog += 1
            bought += 1
        if cash < -1e-8:
            raise ValueError("现金透支")
        pos = buys_up = waiting = 0
        marked = 0.0
        for i in range(slots):
            j = held[i]
            if j < 0:
                continue
            pos += 1
            ratio = z[d, j, 2] / basis[i]
            marked += capital[i] * ratio
            buys_up += int(ratio > 1 + 1e-10)
            peak[i] = max(peak[i], z[d, j, 2])
            if not pending[i]:
                anchor = entry[i] - 1
                g = group[i]
                pending[i] = _exit(
                    mode,
                    d - entry[i],
                    z[d, j, 3] > 0,
                    z[d, j, 4],
                    z[d, j, 5],
                    basis[i],
                    peak[i],
                    sec[d, g],
                    sec[anchor, g],
                    segment[d, g] == segment[anchor, g],
                )
                # 只有事后等待同类行情的扩展网格才提供按日确认表。固定到期优先。
                if wave is not None and not pending[i] and wave[d, g]:
                    pending[i] = 9
                if pending[i]:
                    exit_at[i] = d
            waiting += int(pending[i] != 0)
            if keep and d == stop - 1:
                ix = log_id[i]
                trades[ix, 5] = capital[i] * ratio
                trades[ix, 6] = d - entry[i]
                trades[ix, 7] = exit_at[i] if pending[i] else -1
        prev = nav
        nav = cash + marked
        if not np.isfinite(nav) or nav < 0:
            raise ValueError("无效净值")
        change = nav / prev - 1 if prev > 0.0 else 0.0
        best = max(best, change)
        worst = min(worst, change)
        high = max(high, nav)
        dd = max(dd, 1 - nav / high)
        exposure += marked / nav if nav > 0 else 0.0
        if d == stop - 1 or years[d] != years[d + 1]:
            yr = nav / year_start - 1 if year_start > 0 else 0.0
            worst_year = min(worst_year, yr)
            positive += int(yr > 1e-10)
            year_start = nav
        planned_n = 0
        free = slots - pos
        if (
            d + 1 < stop
            and free > 0
            and cash > 1e-12
            and gates[market, d]
            and (weekday == 0 or weekday == weekdays[d])
        ):
            budget = cash / free
            last = -1
            for offset in range(ptr[key, d], ptr[key, d + 1]):
                rid = order[rank, offset]
                j = rows[rid, 1]
                if j == last or d < next_ok[j]:
                    continue
                last = j
                g = rows[rid, 2]
                skip = False
                for i in range(slots):
                    if held[i] == j or group[i] == g:
                        skip = True
                        break
                if skip:
                    continue
                for k in range(planned_n):
                    if rows[planned[k], 2] == g:
                        skip = True
                        break
                if skip:
                    continue
                planned[planned_n] = rid
                planned_n += 1
                if planned_n == free:
                    break
        if keep:
            trace[d - left, 0] = nav
            trace[d - left, 1] = cash
            trace[d - left, 2] = pos
            trace[d - left, 3] = planned_n
            trace[d - left, 4] = waiting
            trace[d - left, 5] = bought
            trace[d - left, 6] = sold
            trace[d - left, 7] = marked
            trace[d - left, 8] = cancel
            trace[d - left, 9] = delayed
    return np.array(
        [
            (nav - 1) * 100,
            (nav ** (1 / annual_length) - 1) * 100,
            dd * 100,
            closed,
            wins,
            dates,
            positive,
            worst_year * 100,
            (nav / (1 + best) - 1) * 100,
            pos,
            buys_up,
            writes,
            exposure * 100 / (stop - left),
            failed,
            sell_fail,
            100 * trade_sum / max(1, closed),
            age_sum / max(1, closed),
            best * 100,
            worst * 100,
            gain * 100,
            (nav - 1 - gain) * 100,
        ]
    )


@njit(cache=True, parallel=True)
def many(
    params,
    left,
    stop,
    years,
    weekdays,
    gates,
    z,
    sec,
    segment,
    rows,
    ptr,
    order,
    n_age,
    n_entry,
    years_elapsed,
    wave=None,
):
    result = np.empty((len(params), 21))
    blank = np.zeros((0, 10))
    for i in prange(len(params)):
        result[i] = simulate(
            params[i],
            left,
            stop,
            years,
            weekdays,
            gates,
            z,
            sec,
            segment,
            rows,
            ptr,
            order,
            n_age,
            n_entry,
            years_elapsed,
            blank,
            blank,
            wave,
        )
    return result


def run(params, p, period, market, index, built, record=False, *, wave=None):
    a, b, yr = period
    bar, gaps = market
    args = (
        a,
        b,
        p.years,
        p.weekday,
        p.gates,
        bar,
        index,
        gaps,
        *built,
        len(AGE),
        len(ENTRY),
        yr,
    )
    if not record:
        return many(np.asarray(params, np.int32), *args, wave)
    trace = np.empty((b - a, len(TRACE)))
    trades = np.zeros(((b - a) * int(params[8]), len(TRADES)))
    result = simulate(np.array(params, np.int32), *args, trace, trades, wave)
    return result, trace, trades[: int(result[3] + result[9])]
