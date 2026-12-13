"""归一化现金账户。收盘锁定次日标的与预算，成交受阻不得改选，开盘卖单可跨日。"""

from __future__ import annotations

import numpy as np
from numba import njit, prange

from .common import SIDE
from .rules import MAX_SLOTS

# 内核返回小数，统计展示时再转为百分数。
FIELDS = (
    "total",
    "dd",
    "closed",
    "wins",
    "entry_days",
    "positive_years",
    "worst_year",
    "ex_best_day",
    "exposure",
    "holds",
    "blocked_buy",
    "blocked_sell",
    "opened",
    "turnovers",
)
DAILY = (
    "nav",
    "cash",
    "positions",
    "bids",
    "pending",
    "buys",
    "sells",
    "missed",
    "delayed",
)
LOT = (
    "j",
    "record",
    "signal",
    "entry",
    "exit_signal",
    "exit",
    "reason",
    "spent",
    "units",
    "value",
    "slot",
)
REASONS = (
    "mark",
    "timeout",
    "eligibility",
    "MA",
    "target",
    "stop",
    "trailing",
    "group",
    "profit",
    "renewal",
    "writeoff",
    "missed",
)


@njit(cache=True)
def trigger(bar, opened, peak, age, mode, timeout, path_start, path_today, renewed):
    if bar[3] <= 0:
        return 2
    px = bar[4]
    if np.isfinite(px):
        if mode == 8 or mode == 9 or mode == 26:
            ma = bar[5] if mode == 8 else (bar[6] if mode == 9 else bar[7])
            if px < ma - 1e-10:
                return 3
        if mode in (10, 11, 12, 24, 25):
            target = (
                0.05
                if mode == 10
                else 0.08
                if mode == 11
                else 0.15
                if mode == 12
                else 0.03
                if mode == 24
                else 0.10
            )
            loss = (
                0.04
                if mode == 10
                else 0.08
                if mode == 12
                else 0.07
                if mode == 25
                else 0.05
            )
            change = px / opened - 1
            if change >= target - 1e-10:
                return 4
            if change <= -loss + 1e-10:
                return 5
        if mode == 13 or mode == 14:
            stop = 0.05 if mode == 13 else 0.08
            if px <= peak * (1 - stop) + 1e-10:
                return 6
        if mode == 22 and px > opened and bar[9] > 0:
            return 8
    if mode in (15, 16, 17) and path_start > 0:
        rise = 0.05 if mode == 15 else 0.10 if mode == 16 else 0.15
        if path_today >= path_start * (1 + rise) - 1e-10:
            return 7
    if mode == 23 and renewed:
        return 9
    return 1 if age >= timeout else 0


@njit(cache=True)
def simulate(
    book,
    params,
    daily,
    ri,
    paths,
    renewed,
    left,
    right,
    side,
    record,
    trace,
    lots,
    cap_budget=False,
    wait=0,
    budget_scale=1.0,
    per_group=False,
):
    """订单占用昨日空位。买入日可触发收盘卖出，首个可卖时点是下一交易日开盘。

    cap_budget 为用委托上限预留数量的保守压力情形。wait 额外顺延委托到更晚的开盘。
    """
    bars, gates, weekdays, years, gaps, timeouts = daily
    market, weekday, gap, cool, slots, mode = params
    timeout = timeouts[mode]
    bound = gaps[gap]
    stocks = np.full(MAX_SLOTS, -1, np.int32)
    rec = np.full(MAX_SLOTS, -1, np.int32)
    start = np.zeros(MAX_SLOTS, np.int32)
    cost = np.zeros(MAX_SLOTS)
    units = np.zeros(MAX_SLOTS)
    peak = np.zeros(MAX_SLOTS)
    reason = np.zeros(MAX_SLOTS, np.int32)
    line = np.zeros(MAX_SLOTS, np.int32)
    sells = np.full(bars.shape[1], -100000, np.int32)
    total_orders = 0
    cash = nav = high = year_open = max_growth = 1.0
    draw = exposure = turn = 0.0
    worst = 1e5
    positive = wins = closed = entry_days = holds = no_buy = no_sell = 0
    opened = 0
    reserved = 0.0
    for t in range(left, right):
        if t > left and years[t] != years[t - 1]:
            prev_ret = nav / year_open - 1 if year_open > 0 else -1.0
            positive += int(prev_ret > 0)
            worst = min(worst, prev_ret)
            year_open = nav
        last_nav = nav
        bought = sold = missed = delayed = 0
        # 先尝试卖出；昨日已占用的仓位不在今日待买计划中。
        for a in range(slots):
            j = stocks[a]
            if j < 0 or units[a] == 0:
                continue
            gone = bars[t, j, 3] < 0
            if not gone and not reason[a]:
                continue
            sell = bars[t, j, 0]
            if not gone and sell <= 0:
                delayed += 1
                continue
            value = 0.0 if gone else units[a] * sell * side
            if record:
                idx = line[a]
                lots[idx, 5] = t
                if gone:
                    lots[idx, 6] = 10
                lots[idx, 9] = value
            cash += value
            wins += int(value > cost[a] + 1e-14)
            closed += 1
            holds += t - start[a]
            sold += 1
            sells[j] = t
            stocks[a] = -1
            units[a] = 0.0
            reason[a] = 0
        for a in range(slots):
            j = stocks[a]
            if j < 0 or units[a] > 0 or start[a] > t:
                continue
            reserved -= cost[a]
            idx = line[a]
            if bars[t, j, 8] >= bound:
                if record:
                    lots[idx, 6] = 11
                missed += 1
                stocks[a] = -1
                continue
            spend = cost[a]
            if cap_budget:
                # 附加压力只用实际开盘相对限价的比例，主检验不设本金或申报股数。
                spend *= min(1.0, (10000.0 + bars[t, j, 8]) / (10000.0 + bound))
            if spend <= 0 or spend > cash + 1e-9:
                raise ValueError("计划金额未在昨日预留")
            cash = max(0.0, cash - spend)
            cost[a] = spend
            peak[a] = bars[t, j, 1]
            units[a] = spend * side / peak[a]
            bought += 1
            turn += spend / last_nav
            if record:
                lots[idx, 3], lots[idx, 7], lots[idx, 8] = t, spend, units[a]
        entry_days += int(bought > 0)
        no_buy += missed
        no_sell += delayed
        value = 0.0
        opened = pending = busy = 0
        for a in range(slots):
            j = stocks[a]
            if j < 0:
                continue
            busy += 1
            if units[a] == 0:
                continue
            opened += 1
            bar = bars[t, j]
            if not np.isfinite(bar[2]) or bar[2] <= 0:
                raise ValueError("持有期盯市价异常")
            marked = units[a] * bar[2]
            value += marked
            if record:
                lots[line[a], 9] = marked
            if not reason[a]:
                peak[a] = max(peak[a], bar[2])
                entry = start[a]
                initial, today = 0.0, 0.0
                if mode in (15, 16, 17) and rec[a] >= 0:
                    w = ri[rec[a], 2]
                    confirm = ri[rec[a], 0]
                    initial = paths[w, entry - 1 - confirm]
                    if t - confirm < paths.shape[1]:
                        today = paths[w, t - confirm]
                next_event = mode == 23 and renewed[t, j]
                reason[a] = trigger(
                    bar,
                    bars[entry, j, 1],
                    peak[a],
                    t - entry + 1,
                    mode,
                    timeout,
                    initial,
                    today,
                    next_event,
                )
                if record and reason[a]:
                    lots[line[a], 4] = t
                    lots[line[a], 6] = reason[a]
            pending += int(reason[a] != 0)
        nav = cash + value
        if last_nav > 0:
            max_growth = max(max_growth, nav / last_nav)
        if nav > 0:
            exposure += value / nav
        high = max(high, nav)
        draw = max(draw, 1 - nav / high)
        placed = 0
        if (
            busy < slots
            and cash - reserved > 1e-12
            and gates[t, market]
            and (not weekday or weekdays[t] == weekday)
            and t + 1 + wait < right
        ):
            per = min((cash - reserved) / (slots - busy), nav / slots * budget_scale)
            for k in range(book.shape[1]):
                j, ref = book[t, k]
                if j < 0 or busy == slots:
                    break
                if t - sells[j] < cool:
                    continue
                free = -1
                duplicate = False
                for a in range(slots):
                    if stocks[a] < 0:
                        if free < 0:
                            free = a
                    elif stocks[a] == j or (
                        per_group
                        and rec[a] >= 0
                        and ref >= 0
                        and ri[rec[a], 2] == ri[ref, 2]
                    ):
                        duplicate = True
                if duplicate or free < 0:
                    continue
                stocks[free] = j
                rec[free] = ref
                start[free] = t + 1 + wait
                cost[free] = per
                units[free] = 0.0
                reason[free] = 0
                reserved += per
                line[free] = total_orders
                if record:
                    lots[total_orders, 0], lots[total_orders, 1] = j, ref
                    lots[total_orders, 2] = t
                    lots[total_orders, 6] = 0
                    lots[total_orders, 7] = per
                    lots[total_orders, 10] = free
                total_orders += 1
                busy += 1
                placed += 1
        if record:
            trace[t - left, 0] = nav
            trace[t - left, 1] = cash
            trace[t - left, 2] = opened
            trace[t - left, 3] = placed
            trace[t - left, 4] = pending
            trace[t - left, 5] = bought
            trace[t - left, 6] = sold
            trace[t - left, 7] = missed
            trace[t - left, 8] = delayed
    change = nav / year_open - 1 if year_open > 0 else -1.0
    positive += int(change > 0)
    worst = min(worst, change)
    return (
        nav - 1,
        draw,
        float(closed),
        float(wins),
        float(entry_days),
        float(positive),
        worst,
        nav / max_growth - 1,
        exposure / (right - left),
        float(holds),
        float(no_buy),
        float(no_sell),
        float(opened),
        turn,
    ), total_orders


@njit(cache=True, parallel=True)
def batches(books, matrix, daily, ri, paths, renewed, left, right, side):
    count = len(matrix)
    out = np.empty((len(books) * count, len(FIELDS)), np.float32)
    blank = np.empty((0, 0))
    for k in prange(len(out)):
        stats, _ = simulate(
            books[k // count],
            matrix[k % count],
            daily,
            ri,
            paths,
            renewed,
            left,
            right,
            side,
            False,
            blank,
            blank,
            False,
            0,
            1.0,
            False,
        )
        for j in range(len(FIELDS)):
            out[k, j] = stats[j]
    return out


def trace_book(z, info, book, rule, left, right, side=SIDE, **opts):
    if not (z.first <= left < right <= len(z.p.days)) or not 0 < side <= 1:
        raise ValueError("无效的回放窗口或成本")
    trace = np.empty((right - left, len(DAILY)))
    lots = np.full(((right - left) * rule.slots, len(LOT)), -1.0)
    if rule.exit == 23:
        renew = np.zeros_like(z.eligible)
        renew[info.ri[:, 0], info.ri[:, 1]] = True
    else:
        renew = np.empty((0, 0), bool)
    stats, n = simulate(
        book,
        np.array(rule.order, np.int32),
        z.daily,
        info.ri,
        info.paths,
        renew,
        left,
        right,
        side,
        True,
        trace,
        lots,
        **opts,
    )
    return dict(zip(FIELDS, stats, strict=True)), trace, lots[:n]
