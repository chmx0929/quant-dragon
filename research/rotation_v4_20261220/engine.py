"""两本现金账、每本最多两笔旧仓。买入从前一晚冻结，先扣买款再收卖款。
所有订单各自成交，两份卖出队列互不重置。汇总胜负只在两侧都清仓后进行。
"""

from __future__ import annotations

from math import log, sqrt

import numpy as np
import pandas as pd
from numba import njit

from research.exit_v4_20261220.design import scene
from research.multi_v4_20261220.engine import fill

from . import rules as r
from .decisions import action, candidate, fraction
from .inputs import DIRECT, FIRST

# 计算中使用日序号，报告时转换。slot 编号 0、1 属左侧，2、3 属右侧。
DAYS = "nav cash dd n win held plan buys used release gross reserved reset left_w swap_orders swap_buys expired extensions fails orders".split()
BANK = (
    "cash value money bp reason source target cap q m normal held histL histB".split()
)
LOT = "s entry sold value qty cost high bought px limit left0 left1 sold0 sold1 ask0 ask1 sell0 sell1 new0 new1 first0 first1 lift0 lift1 overdue age initial pnl attr weakness quality market extend allowed status link".split()
N_DAY, N_B, N_L = len(DAYS), len(BANK), len(LOT)
FIELDS = "gain dd win n sharpe vol gross worst top1 top3 t6 peak_age orders switched switch_buys early extended attempts delayed reject gain_weakest_year".split()
NSTAT = len(FIELDS)
# 0 不可用、1 首单、2 同步换入、3 同股、4 满、5 机会不符、6 可用款不足、7 额外门
VERDICT = "skip buy together same full hold cash filter".split()


# shock 各列由调用者预置。只在交易发生时应用，绝不能提前泄露拒单。
# 0/1 负一时拒绝当天所有买/卖，正值只拒特定证券；2 买入信号日的持有期变动；
# 3 特殊漏单、4/5 首次可成交买卖比例、6 限制开盘、7 单信号取消指定换股、
# 8/9 特定信号卖出拒绝 / 推迟指定年龄，10 拒绝某一整侧的买单。
def faults(t):
    return np.zeros((len(t.day), 11), np.int32)


@njit(cache=True)
def match(t, i, c, mode, buy, bp, fail, restriction):
    row = t.bars[i, c]
    dep = t.depth[i, c]
    if mode == 16 or restriction > 0:
        # 撤掉全部或指定的开盘优势，且不在缺分钟证据时推定成交。
        u, v = fill(row, dep, t.day[i], 9, buy, bp, fail)
        if mode == 16 or restriction == 2:
            bound = dep[4 if buy else 5]
            if bound < 0 or (bound >= u if buy else bound <= u):
                v = 0
        return u, v
    if 17 <= mode <= 19:
        # 无开盘改善时，开盘严格穿过限价才考虑第一根有效分钟的上／下界。
        # 先按未改动的日高低判断能否执行，分钟只用于估值。单价模式还要求高低一致。
        assert len(dep) == 10
        u, v = fill(row, dep, t.day[i], 9 if mode == 19 else 1, buy, bp, fail)
        if not v or (mode != 19 and t.day[i] >= DIRECT):
            return u, v
        if dep[8] > 0 and dep[9] > 0 and (mode != 18 or dep[8] == dep[9]):
            if buy and row[1] < u:
                return u, min(u, int(dep[8]))
            if not buy and row[1] > u:
                return u, max(u, int(dep[9]))
        return u, v
    return fill(row, dep, t.day[i], mode, buy, bp, fail)


def mode_arg(mode):
    if mode in ("first_minute", "first_equal", "first_only"):
        return ("first_minute", "first_equal", "first_only").index(mode) + 17, 0
    if mode == "hard":
        return 16, 0
    if mode == "hard_late":
        return 16, 1
    if mode == "direct_late":
        return 1, 1
    if mode == "directFive_late":
        return 12, 1
    if mode == "five_late":
        return 2, 1
    return scene(mode)


@njit(cache=True)
def closed_ratio(hist, cnt, j, leg):
    if cnt[j, leg] < 12:
        return 1.0
    ratio = 1.0
    for k in range(12):
        ratio *= hist[j, leg, (cnt[j, leg] + k) % 12]
    return ratio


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
    single = weights[index[lo], 1] == 100
    if single:
        cash[0] = 1.0
        cash[1] = 0.0
    hist = np.ones((2, 2, 12))
    cnt = np.zeros((2, 2), np.int32)
    # 每侧 2 个持仓槽，每槽两个互不重置的卖出批次
    sig = np.full(4, -1, np.int32)
    due = np.full((4, 2), -1, np.int32)
    improved = np.zeros((4, 2), np.bool_)
    cutonce = np.zeros((4, 2), np.bool_)
    src = np.zeros(4, np.int32)
    units = np.zeros(4)
    basis = np.zeros(4)
    high = np.zeros(4)
    spent = np.zeros(4)
    amount = np.zeros(4)
    paid = np.zeros(4)
    prior_mark = np.zeros(4)
    pieces = np.zeros((4, 2))
    group = np.zeros((end - lo + 1, 4))  # 成本、未清侧数、累计卖收、对数贡献
    freeze = np.zeros(2)
    ratio = np.zeros(2)
    bp = np.zeros(2, np.int32)
    swap = np.zeros(2, np.int32)
    holding = np.zeros(2)
    possible = np.zeros(2, np.int32)
    value = np.zeros(2)
    profit = np.zeros(4)
    today = np.zeros(4, np.int32)
    # 最大天数放足压力情况。集中度按实际成本/成交前净值计。
    ages = np.zeros(64)
    # 二级换股试验可额外索取四项互斥行为和成交统计。其它网格保留相同列。
    half_actions = whole_actions = residue_actions = split_sales = 0
    scale = np.zeros(4)
    nav = prev = peak = 1.0
    dd = rs = rsq = exposure = worst = 0.0
    n = won = comments = switches = switch_buys = early = extra = attempts = delays = (
        reject
    ) = 0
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
            and sig[0] + sig[1] + sig[2] + sig[3] == -4
        ):
            if trace:
                changes[row] = 0.0
            continue
        bought = posted = renewed = sold = winner = delay = submitted = expired = ns = (
            nb
        ) = 0
        used = release = 0.0
        # 当天原有的持仓只剩收盘处理时再释放空位。买卖不交换资格。
        for j in range(2):
            if freeze[j] <= 0:
                continue
            s = i - 1
            c = t.code[s]
            p = book[index[s], j]
            k = j * 2 + int(sig[j * 2] >= 0)
            assert sig[k] < 0 and freeze[j] <= cash[j] + 1e-10
            defect = ev[i, 3]
            fail = (
                ev[i, 0] == -1
                or ev[i, 0] == c + 1
                or (swap[j] > 0 and (defect == 1 or ev[s, 7] == 1))
            )
            fail = fail or ev[i, 10] == j + 1
            limit, px = match(t, i, c, mode, True, bp[j], fail, ev[i, 6])
            if details:
                ll = lots[row, k]
                ll[0] = s + 1
                ll[7] = 1
                ll[8] = px
                ll[9] = limit
                ll[35] = swap[j]
            if px > 0:
                part = 0.01 * ev[i, 4] if ev[i, 4] > 0 else 1.0
                cost = px * 0.01 * t.bars[i, c, 7]
                charge = freeze[j] * px / limit * part
                cash[j] -= charge
                assert cash[j] >= -1e-9
                used += charge
                bought += 1
                if swap[j] > 0:
                    nb += 1
                sig[k] = s
                src[k] = swap[j]
                basis[k] = cost
                high[k] = cost
                units[k] = charge / cost
                amount[k] = charge
                scale[k] = charge / prev
                paid[k] = spent[k] = prior_mark[k] = 0.0
                # 下标 0 是可提前退出份，1 是余份。旧 5/7 分批也使用这两份。
                active = p[22] == 1 or p[22] == 2 * t.leg[s]
                pieces[k, 0] = 0.01 * p[19] if active and p[19] < 100 else 0.0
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
            swap[j] = 0
            freeze[j] = 0.0
        value[0] = value[1] = 0.0
        holding[0] = holding[1] = 0.0
        possible[0] = possible[1] = 0
        stock_block = False
        # 若同一侧恰有两笔平仓，先按买入早晚入 12 笔历史。
        for j in range(2):
            left = 2 * j
            reverse = sig[left] > sig[left + 1] >= 0
            for v in range(2):
                k = left + (1 - v if reverse else v)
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
                    ll[35] = src[k]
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
                            or (defect == 3 and src[k] > 0)
                            or (defect == 4 and z == 0)
                            or (defect == 5 and z == 1)
                        )
                        if defect == 6 and i > lo and ev[i - 1, 7] == 2:
                            fail = True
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
                    before = basis[k] if age == 1 else t.bars[i - 1, c, 8]
                    spent[k] += abs(px / before - 1.0)
                if details:
                    ll[2] = flow
                    ll[3] = prior_mark[k]
                    ll[27] = profit[k]
                    for z in range(2):
                        ll[10 + z] = pieces[k, z]

        # 在这个位置所有当天成交都已结算。提前触发和常规到期都只在次日或以后报单。
        for k in range(4):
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
            available = t.code[i] >= 0 and candidate(feed, book[index[i], j], i)[0] > 0
            if available and p[29] > 0:
                # 看到旧股的换出理由不等于能买。两边当日结算完成才核对明早的新增资格。
                incoming = book[index[i], j]
                factor = candidate(feed, incoming, i)[0]
                free = cash[j] + value[j]
                rate = (
                    0.25 if closed_ratio(hist, cnt, j, t.leg[i]) < 1.0 - 1e-11 else 0.5
                )
                cap = 0.625 if incoming[21] == 625 else incoming[21] * 0.01
                money = min(
                    cash[j] / free,
                    cap - value[j] / free,
                    min(factor * rate, 0.625) * incoming[20] * 0.01,
                )
                available = (
                    not stock_block and holding[j] == 1 and money >= 0.05 - 1e-12
                )
                if p[29] == 2 and not single and holding[1 - j] == 0:
                    opposite = candidate(feed, book[index[i], 1 - j], i)[0]
                    rate_b = (
                        0.25
                        if closed_ratio(hist, cnt, 1 - j, t.leg[i]) < 1.0 - 1e-11
                        else 0.5
                    )
                    if rate_b * opposite >= 0.05 - 1e-12:
                        available = False
            result = action(
                feed, p, i, s, c, basis[k], high[k], available, ev[s, 2], spent[k]
            )
            a, b, upgrade, permit, extend, h, q, m = result
            if len(stats) > NSTAT:
                free_first = pieces[k, 0] > 0 and due[k, 0] < 0
                free_last = pieces[k, 1] > 0 and due[k, 1] < 0
                if b == 7 and free_last:
                    if p[19] == 100 or free_first:
                        whole_actions += 1
                    else:
                        residue_actions += 1
                elif a == 7 and free_first and not b and free_last:
                    half_actions += 1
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
                        if cause in (6, 7):
                            early += 1
                        if cause in (1, 9):
                            expired += 1
                        if leg == 0:
                            ages[min(63, age)] += scale[k] * pieces[k, z]
                        if details:
                            ll[18 + z] = cause
                if due[k, z] >= 0:
                    any_due = True
                else:
                    remains = True
            if p[24] >= 8 and any_due and not remains and not permit and available:
                # 只有当天已尝试卖出的残留份额才触发。明早的到期单自身不能触发这条补救。
                tried = (pieces[k, 0] > 0 and due[k, 0] + lag <= i) or (
                    pieces[k, 1] > 0 and due[k, 1] + lag <= i
                )
                if tried and t.code[i] != c and not stock_block and holding[j] == 1:
                    gate = p[24]
                    permit = (
                        gate == 8
                        or (gate == 9 and q >= 0)
                        or (gate == 10 and m >= 0)
                        or (gate == 11 and q >= 0 and m >= 0)
                        or (gate == 12 and q >= 0)
                    )
                    if gate == 12 and not single and holding[1 - j] == 0:
                        opposite = candidate(feed, book[index[i], 1 - j], i)[0]
                        rate_b = (
                            0.25
                            if closed_ratio(hist, cnt, 1 - j, t.leg[i]) < 1.0 - 1e-11
                            else 0.5
                        )
                        if rate_b * opposite >= 0.05 - 1e-12:
                            permit = False
            if permit and (any_due or p[8] == 8):
                possible[j] = s + 1
            # 同晚若利润保护已经触发所有余份，不把满足强势条件误算为实际续持。
            if remains:
                renewed += extend
            if details:
                ll[6] = high[k]
                ll[29] = h
                ll[30] = q
                ll[31] = m
                ll[32] = extend if remains else 0
                ll[33] = int(permit)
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
        for k in range(4):
            if today[k] == 0:
                continue
            k0 = today[k] - 1 - lo
            group[k0, 3] += factor * profit[k]
            if details:
                lots[row, k, 28] = factor * profit[k]
        # 当日完成的合并交易只记一次。总回款、对数贡献不参与策略交易判断。
        for k in range(4):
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
                if single and j == 1:
                    ratio[j] = 0.0
                    continue
                p = book[index[i], j]
                mult, bid = candidate(feed, p, i)
                local = cash[j] + value[j]
                leg = t.leg[i]
                histmult = closed_ratio(hist, cnt, j, leg)
                limit_weight = 0.625 if p[21] == 625 else p[21] * 0.01
                full = min(0.625, (0.25 if histmult < 1.0 - 1e-11 else 0.5) * mult)
                quota = full
                reason = 0
                if mult <= 0:
                    reason = 7 if t.budget[0, p[0], i] > 0 else 0
                elif stock_block:
                    reason = 3
                elif holding[j] >= 2:
                    reason = 4
                elif holding[j] and (not possible[j] or p[20] == 0):
                    reason = 5
                else:
                    if holding[j]:
                        quota = min(
                            quota * p[20] * 0.01, limit_weight - value[j] / local
                        )
                        bid = max(0, bid + p[25])
                    quota = min(quota, cash[j] / local)
                    if quota < 0.05 - 1e-12:
                        reason = 6
                    else:
                        ratio[j] = quota
                        bp[j] = bid
                        reason = 1
                        posted += 1
                        if holding[j]:
                            reason = 2
                            ns += 1
                            swap[j] = possible[j]
                if reason not in (1, 2):
                    ratio[j] = 0.0
                if details:
                    bb = banks[row, j]
                    bb[3] = bid
                    bb[4] = reason
                    bb[5] = swap[j]
                    bb[6] = full
                    bb[7] = limit_weight
                    bb[8] = feed.q[i, p[10]]
                    bb[9] = feed.m[i, p[11]]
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
        switches += ns
        switch_buys += nb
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
            out[14] = ns
            out[15] = nb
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
    stats[13] = switches
    stats[14] = switch_buys
    stats[15] = early
    stats[16] = extra
    stats[17] = attempts
    stats[18] = delays
    stats[19] = reject
    stats[20] = min(weakest, nav / last_year - 1.0)
    if len(stats) > NSTAT:
        stats[21] = half_actions
        stats[22] = whole_actions
        stats[23] = residue_actions
        stats[24] = split_sales


def run(data, policy, start=FIRST, mode="matched", shock=None, end=None):
    x = data.feed
    lo = data.lo(start)
    hi = data.lo(end) if end else len(data.days)
    n = hi - lo
    left, right, weights, index = r.book(data.t, policy)
    assert n > 1 and index[lo] >= 0
    s = np.empty(NSTAT)
    y = np.zeros((n, N_DAY))
    b = np.zeros((n, 2, N_B))
    logbook = np.zeros((n, 4, N_L))
    ev = faults(data.t) if shock is None else shock
    assert ev.shape == (len(data.days), 11)
    trade(
        x,
        np.stack([left, right], axis=1),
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
