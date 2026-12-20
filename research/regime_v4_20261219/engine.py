"""一日一步。信号文件与交易日结算行情分开，持仓期间不更换原股票或卖点。"""

from __future__ import annotations
import numpy as np
import pandas as pd
from numba import njit, prange
from tests.release import simulation
from .inputs import DIRECT

# plan 列。id 正为领涨，负为突破，0 为空仓。vig 为首名门否决标志。
SID, CAP, HOLD, TRAIL, PROFIT, NORMAL, LOW, WINDOW, EXIT, VETO, STOP = range(11)
MODES = [
    "matched",
    "direct_only",
    "one_tick",
    "later",
    "locked",
    "adverse",
    "direct_tick",
    "direct_late",
    "direct_locked",
    "miss_fifth",
    "open_only",
    "no_open_discount",
    "bounded_tick",
    "direct_bounded_tick",
]
LEDGER = simulation.COLUMNS + [
    "id",
    "source",
    "order_id",
    "entry",
    "deferred",
    "qty",
    "verify",
    "limit_sell",
    "cash_used",
    "trigger_date",
]


@njit(cache=True, inline="always")
def quote(quotes, ident, age, day):
    src, col = quotes.index[abs(ident)]
    t = src + age
    if age < 1 or src < 0 or t >= len(quotes.sessions) or quotes.sessions[t] != day:
        raise ValueError("委托或持仓与当日行情错位")
    return quotes.values[t, col]


@njit(cache=True)
def run(days, quotes, plan, lo, hi, mode, capital, keep, omit=-1, observation=False):
    # 参数仅在信号日按当日状态选定。EXIT 为每日可见的收盘转弱退出指令。
    log = np.zeros((hi - lo if keep else 0, 25))
    pending = -1
    lot = -1
    due = -1
    origin = -1
    lot_id = 0
    cash = peak = nav = 1.0
    units = cost = top = fraction = 0.0
    maxdd = 0.0
    n = w = buys = orders = held = small = 0
    logret = np.zeros((2, 64))
    size = np.zeros(2, np.int32)
    strict = mode in (1, 6, 7, 8, 13)
    tick = int(mode in (2, 6, 12, 13))
    bounded_tick = mode in (12, 13)
    delay = int(mode in (3, 7))
    defer = mode in (4, 8)
    for t in range(lo, hi):
        day = days[t]
        sold = won = buy = veto = order = why = deferred = verify = 0
        gain = limit = paid = sale = limit_sell = used = 0.0
        deal_id = lot_id
        legsrc = lot
        oldsignal = origin
        if pending >= 0:
            src = pending
            if src != t - 1 or lot >= 0:
                raise ValueError("委托时序错误")
            p = plan[src]
            deal_id = int(p[SID])
            legsrc = src
            q = quote(quotes, deal_id, 1, day)
            ref, op, high, low, up, down, factor = (
                q[0],
                q[1],
                q[2],
                q[3],
                q[5],
                q[6],
                q[7],
            )
            # 先按当日参考价计算整数分限价。开盘及全日价格只用来判断已确定委托。
            if q[9] and 0 < down < ref < up < 9999900:
                limit = min(
                    (int(ref) * (10000 + int(p[CAP])) - 1) // 10000, int(up) - 1
                )
                unsupported = mode == 5 or not q[12] or (strict and day < DIRECT)
                if (
                    down <= op <= up
                    and 0 < low < limit
                    and factor > 0
                    and limit >= down
                    and t != omit
                    and (mode != 9 or orders % 5 != 0)
                    and (mode != 10 or op < limit and not unsupported)
                ):
                    verify = int(op < limit and unsupported)
                    # 发布包 one_tick 保留为每股一分的额外惩罚，另有受日线高低价约束的冲击模拟。
                    paid = min(limit, high if unsupported or mode == 11 else op + tick)
                    if bounded_tick:
                        paid = min(paid, high)
                    cost = top = paid * 0.01 * factor
                    if capital > 0:
                        lots = min(
                            10000,
                            int(np.floor(cash * fraction * capital / limit + 1e-10)),
                        )
                        used = lots * paid / capital
                    else:
                        used = cash * fraction * paid / limit
                    if used > 0:
                        units = used / cost
                        cash -= used
                        lot = src
                        lot_id = deal_id
                        due = origin = -1
                        buys += 1
                        buy = 1
            pending = -1
        value = 0.0
        if lot >= 0:
            age = t - lot
            q = quote(quotes, lot_id, age, day)
            if 0 <= due <= t:
                if age < 2 or buy:
                    raise ValueError("买入日卖出")
                px = -1.0
                limit_sell = q[6]
                # sale 只在开盘高于下界且可执行时为真。跌停开盘还要确认当日打开。
                if q[10]:
                    if not (q[1] > q[6] and q[2] > q[6] and q[3] > 0 and q[7] > 0):
                        raise ValueError("无法严格穿过卖价")
                    px = q[13]
                    if mode == 5 or not q[12] or (strict and day < DIRECT):
                        px = max(q[6], q[3]) * 0.01 * q[7]
                        verify = 1
                    elif tick:
                        px = (
                            max(q[6], q[3] if bounded_tick else 0.0, q[1] - 1)
                            * 0.01
                            * q[7]
                        )
                elif not defer and q[11] and q[6] > 0 and q[1] == q[6] and q[2] > q[6]:
                    px = q[6] * 0.01 * q[7]
                if px > 0:
                    sale = px
                    cash += px * units
                    gain = px / cost - 1
                    side = int(lot_id < 0)
                    logret[side, size[side] % 64] = 1 + gain
                    size[side] += 1
                    n += 1
                    sold = 1
                    won = int(gain > 1e-11)
                    w += won
                    lot = due = origin = -1
                    lot_id = 0
                else:
                    deferred = 1
            if lot >= 0:
                mark = q[8]
                if not np.isfinite(mark) or mark <= 0:
                    if observation:
                        # 只针对尚未兑现的观察样本。保留此前记录，绝不制造卖出标签。
                        return (
                            nav,
                            maxdd,
                            n,
                            w,
                            orders,
                            buys,
                            held,
                            small,
                            log[: t - lo],
                        )
                    raise ValueError("持仓无盯市依据")
                value = units * mark
                top = max(top, mark)
                held += 1
                if due < 0:
                    p = plan[lot]
                    if age >= p[HOLD]:
                        why = 1
                    elif p[TRAIL] > 0 and mark <= top * (1 - p[TRAIL] * 0.01 + 1e-11):
                        why = 2
                    elif p[PROFIT] > 0 and mark >= cost * (
                        1 + p[PROFIT] * 0.01 - 1e-11
                    ):
                        why = 3
                    elif p[STOP] > 0 and mark <= cost * (1 - p[STOP] * 0.01 + 1e-11):
                        why = 4
                    elif plan[t, EXIT] == 1 or (plan[t, EXIT] == 2 and mark < cost):
                        why = 5
                    if why:
                        origin = t
                        due = t + 1 + delay
                        oldsignal = t
        nav = cash + value
        if not (cash >= -1e-10 and nav > 0 and np.isfinite(nav)):
            raise ValueError("资金或净值错误")
        peak = max(peak, nav)
        dd = 1 - nav / peak
        maxdd = max(maxdd, dd)
        if lot < 0:
            p = plan[t]
            veto = int(p[VETO])
            if p[SID] != 0:
                side = int(p[SID] < 0)
                k = int(p[WINDOW])
                mult = 1.0
                if k > 0 and size[side] >= k:
                    for z in range(size[side] - k, size[side]):
                        mult *= logret[side, z % 64]
                fraction = p[LOW] if mult < 1 - 1e-11 else p[NORMAL]
                if not 0 < fraction <= 0.50 or k < 0 or k > 64:
                    raise ValueError("仓位不在研究范围内")
                pending = t
                order = 1
                orders += 1
                small += int(fraction < 0.5)
        if keep:
            row = (
                nav,
                cash,
                dd,
                float(sold),
                float(won),
                gain,
                float(int(lot >= 0)),
                float(order),
                float(veto),
                fraction if order else 0.0,
                float(buy),
                paid,
                float(why),
                limit,
                sale,
                float(deal_id),
                float(legsrc),
                plan[t, SID] if order else 0.0,
                float(buy),
                float(deferred),
                units if lot >= 0 else 0.0,
                float(verify),
                limit_sell,
                used,
                float(oldsignal),
            )
            for j in range(25):
                log[t - lo, j] = row[j]
    return nav, maxdd, n, w, orders, buys, held, small, log


@njit(cache=True, parallel=True)
def grid(days, quotes, plans, starts, ends, modes):
    n = len(plans)
    # 异常任务不能留下未初始化结果，调用方还要校验净值严格为正。
    result = np.zeros((n, len(starts), len(modes), 8))
    for i in prange(n):
        for j in range(len(starts)):
            for u in range(len(modes)):
                stats = run(
                    days, quotes, plans[i], starts[j], ends[j], modes[u], 0.0, False
                )
                result[i, j, u, 0] = stats[0]
                result[i, j, u, 1] = stats[1]
                result[i, j, u, 2] = stats[2]
                result[i, j, u, 3] = stats[3]
                result[i, j, u, 4] = stats[4]
                result[i, j, u, 5] = stats[5]
                result[i, j, u, 6] = stats[6]
                result[i, j, u, 7] = stats[7]
    return result


def simulate(x, plan, start=20170101, end=20261231, mode="matched", capital=0, omit=-1):
    lo, hi = x.days.searchsorted([start, end + 1])
    assert 0 <= lo < hi and len(plan) == len(x.days)
    a = run(x.days, x.bars, plan, lo, hi, MODES.index(mode), float(capital), True, omit)
    return pd.DataFrame(
        a[-1], index=x.days[lo:hi].astype(int), columns=LEDGER
    ).rename_axis("day")


def metrics(frame, initial=1.0):
    d = simulation.metrics(frame, initial)
    d.update(
        days=len(frame),
        log_ann=np.log1p(d["gain"]) * 242 / len(frame),
        deferred=int(frame.deferred.sum()),
        verify=int(frame.verify.sum()),
    )
    d["score"] = (
        d["log_ann"] + 0.65 * ((d["w"] + 5) / (d["n"] + 10) - 0.5) - 0.8 * d["dd"]
    )
    return d
