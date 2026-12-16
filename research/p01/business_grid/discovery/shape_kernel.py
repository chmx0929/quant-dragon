"""每个成交事件只计算一次不同退出日的收盘净值、回撤和终值。"""

import numpy as np
from numba import njit, prange

# 不保存浮点成交次数，价格与回撤保留双精度。
DTYPE = np.dtype([("n", "<i2"), ("w", "<i2"), ("equity", "<f8"), ("dd", "<f8")])


@njit(cache=True, parallel=True)
def summarize(sale, events, days, codes, opening, mark, stop):
    obs = np.empty((len(sale), 6))
    for index in prange(len(sale)):
        row = events[index]
        first = days[row] + 1
        j = codes[row]
        end = sale[index]
        cash = 1.0
        high = low = 1.0
        worst = 0.0
        if first >= stop:
            obs[index] = np.array([1.0, 1.0, 1.0, 0.0, 0.0, 0.0])
            continue
        entry = opening[first, j]
        for t in range(first, min(end + 1, stop)):
            cash = (opening[t, j] if t == end else mark[t, j]) / entry
            high = max(high, cash)
            low = min(low, cash)
            worst = max(worst, 1.0 - cash / high)
        obs[index, 0] = cash
        obs[index, 1] = low
        obs[index, 2] = high
        obs[index, 3] = worst
        obs[index, 4] = 1.0 if end < stop else 0.0
        obs[index, 5] = 1.0 if cash > 1.0 + 1.0e-12 and end < stop else 0.0
    return obs


def intervals(sales, days, codes, opening, mark, stop, zero=None):
    m = sales.shape[0]
    span = len(opening) + 1
    keys = np.arange(m, dtype=np.int32)[:, None] * np.int32(span) + sales.astype(
        np.int32
    )
    if keys.size and (
        keys.max() >= np.iinfo(np.int32).max or keys.min() < 0 or m * span >= 2**31
    ):
        raise ValueError("事件编号过大")
    # 唯一键只共用计算，不将后来成交情况用于首选。
    unique, inverse = np.unique(keys, return_inverse=True)
    exit_day = unique % span
    row = unique // span
    data = summarize(exit_day, row, days, codes, opening, mark, stop)
    if not np.isfinite(data).all() or not (data[:, 1] >= 0).all():
        raise ValueError("交易期间估值缺失")
    loss = np.flatnonzero(data[:, 1] == 0)
    if len(loss):
        if zero is None or not np.all(
            (data[loss, 0] == 0)
            & (data[loss, 3] == 1)
            & (exit_day[loss] < stop)
            & (zero[codes[row[loss]]] == exit_day[loss])
        ):
            raise ValueError("非退市日出现估值归零")
        for u in loss:
            i = row[u]
            marks = mark[days[i] + 1 : exit_day[u], codes[i]]
            if not (marks > 0).all():
                raise ValueError("退市前估值缺失")
    return inverse.reshape(keys.shape).astype(np.int32), exit_day.astype(np.int32), data


@njit(cache=True, parallel=True)
def replay(
    records, start, positions, days, summary, exit_day, entries, first, stop, offset
):
    for b in prange(len(records)):
        begin = start[b + offset]
        end = start[b + offset + 1]
        while begin < end and days[positions[begin]] < first:
            begin += 1
        # 退出日当晚即可再次发出信号。
        next_event = np.empty(stop + 1, np.int32)
        at = end
        for day in range(stop, -1, -1):
            if at > begin and days[positions[at - 1]] >= day:
                while at > begin and days[positions[at - 1]] >= day:
                    at -= 1
            next_event[day] = at
        for k in range(records.shape[1]):
            count = wins = 0
            peak = value = 1.0
            dd = 0.0
            at = begin
            while at < end:
                eid = positions[at]
                if days[eid] >= stop - 1:
                    break
                s = entries[eid, k]
                count += int(summary[s, 4])
                wins += int(summary[s, 5])
                dd = max(dd, summary[s, 3], 1.0 - summary[s, 1] * value / peak)
                peak = max(peak, summary[s, 2] * value)
                value *= summary[s, 0]
                sold = exit_day[s]
                if sold >= stop or value <= 0:
                    break
                at = next_event[sold]
            records[b, k]["n"] = count
            records[b, k]["w"] = wins
            records[b, k]["equity"] = value
            records[b, k]["dd"] = dd


@njit(cache=True)
def full(days, positions, opening, mark, codes, sales, first, last, k):
    n = w = 0
    peak = wallet = 1.0
    dd = 0.0
    held = -1
    a = 0
    pending = -1
    stock = -1
    cost = units = 0.0
    value = 1.0
    for day in range(first, last):
        if pending >= 0:
            held = int(sales[pending, k])
            stock = int(codes[pending])
            units = wallet / opening[day, stock]
            cost = wallet
            wallet = 0.0
            pending = -1
        if day == held:
            wallet = opening[day, stock] * units
            n += 1
            w += int(wallet > cost * (1.0 + 1e-12))
            held = -1
        value = wallet + units * mark[day, stock] if held >= 0 else wallet
        peak = max(peak, value)
        dd = max(dd, 1.0 - value / peak)
        while a < len(positions) and days[positions[a]] < day:
            a += 1
        if wallet > 0 and held < 0 and a < len(positions) and days[positions[a]] == day:
            pending = positions[a]
    return n, w, value, dd
