"""日初委托、14:50 撤原单和 14:58 收盘委托的离线时序假设。

一次只允许一只。撤单方案假设剩余委托全部撤销且已收到确认。另做未确认保留原单、
成交证据缺失和撤单时间扰动。分钟只帮助检验成交和指定时刻的观察，不代表真实回报。
"""

import numpy as np
import pandas as pd
from numba import njit

from research.regime_v4_20261219.engine import quote
from .config import DIRECT, base, read, states, write, marked
from .account import price, sell, pay, gate, simulate
from .minutes import (
    build,
    AGE,
    BEFORE,
    CALL,
    AMAX,
    AMIN,
    PRICE,
    HIGH,
    OPEN_H,
    OPEN_L,
    UNTIL,
    ALL_OK,
)

STAMP = "31fd7b8efade7cb5872d35dc35cc576743e7f60f347875df67555ca5a7ed85ae"
COLUMNS = "nav cash drawdown sold win gain held order veto fraction bought paid trigger limit sale id source deferred verify signal action attempted call_fill absent ambig contact instant delay sold_fen budget minute cancel path affected report".split()
N = 35
assert len(COLUMNS) == N
SCENES = (
    "cert",
    "daily",
    "no_ack",
    "late_ack",
    "open",
    "direct",
    "repair",
    "outage",
    "strict_path",
    "early_ack",
)
# 1 到期或回撤触发后的卖出日只做收盘竞价，2 满期日收盘，3 首次卖单抬价，撤单确认后改收盘。
# 4 低价买单未成，撤单确认后恢复原价。5 只在收盘买。6 从 T+1 起盘中满足条件则提前安排收盘卖出。
ORIGINAL = (0, 0, 0, 0)


@njit(cache=True)
def visible(condition, minute, ref, op, upper, cost, mark, peak):
    """截至 14:45。只用盘前的复权成本与昨收比，不用今天的复权因子反推。"""
    if condition == 0:
        return True
    last = minute[PRICE]
    if last <= 0 or ref <= 0:
        return False
    k = abs(condition)
    if k == 1:
        ok = last >= ref
    elif k == 2:
        ok = 100 * last >= 102 * ref
    elif k == 3:
        ok = 100 * last >= 105 * ref
    elif k == 4:
        ok = 100 * last <= 98 * ref
    elif k == 5:
        ok = last >= op
    elif k == 6:
        ok = 100 * last <= 98 * minute[HIGH]
    elif k == 7:
        ok = 100 * last <= 97 * minute[HIGH]
    elif k == 8:
        ok = last * mark >= ref * cost
    elif k == 9:
        ok = 100 * last * mark <= 97 * ref * peak
    elif k == 10:
        ok = last == upper
    elif k == 11:
        ok = 100 * last * mark >= 110 * ref * cost
    elif k == 12:
        ok = 100 * last * mark <= 97 * ref * cost
    else:
        raise ValueError("未知盘中条件")
    return ok if condition > 0 else not ok


@njit(cache=True)
def calc(days, bars, p, m, trace, lo, hi, policy, scene, share):
    typ, bp, daily_gate, watch = policy
    log = np.zeros((hi - lo, N))
    cash = nav = highwater = 1.0
    units = peak = mark = cost = fraction = 0.0
    gains = np.ones((2, 12))
    totals = np.zeros(2, np.int64)
    lot = pending = due = -1
    cause = identity = 0
    active = False
    for t in range(lo, hi):
        d = days[t]
        sold = win = held = order = veto = bought = trigger = deferred = verify = (
            action
        ) = attempted = fill = absent = ambig = contact = instant = cancel = (
            affected
        ) = reported = 0
        gain = paid = limit = sale = out = budget = minute_px = path = 0.0
        src = lot
        sid = identity
        elapsed = 0
        if pending >= 0 or lot >= 0:
            if pending >= 0:
                if pending != t - 1 or lot >= 0:
                    raise ValueError("单仓时钟")
                src = pending
                sid = int(p[src, 0])
            h = t - src
            q = quote(bars, sid, h, d)
            o = trace[src, h if h <= AGE else 0]
            op, hi_px, lo_px, cl, ref, up, down, fac = (
                q[1],
                q[2],
                q[3],
                q[4],
                q[0],
                q[5],
                q[6],
                q[7],
            )
            ok = 0 < down < ref < up < 9999900
            verified = scene == 4 or (q[12] > 0 and (scene != 5 or d >= DIRECT))
            patch = scene == 6 and not verified
            proof = o[CALL] == 1 and (scene != 8 or o[ALL_OK] == 1)
            may_close = scene != 7 and (proof or scene == 1)
            minute_px = o[PRICE]
            path = o[ALL_OK]
            if pending >= 0:
                if ok and q[9]:
                    cap = int(p[src, 1])
                    planned = typ in (4, 5) and active
                    action = typ if planned else 0
                    discount = bp if planned and typ == 4 else 0
                    limit, first = pay(
                        ref,
                        op,
                        o[OPEN_H] if patch and o[OPEN_H] else hi_px,
                        lo_px,
                        up,
                        down,
                        cap + discount,
                        verified,
                        0,
                        0,
                    )
                    reserve = limit
                    if planned:
                        affected = 1
                        restore = min(
                            (int(ref) * (10000 + cap) - 1) // 10000, int(up) - 1
                        )
                        if typ == 4:
                            # 假设撤单确认前全部成交或全部未成。不能把同一预算重复使用。
                            filled = first > 0 and (
                                op < limit
                                or (o[BEFORE] and o[AMIN] < limit)
                                or scene == 2
                            )
                            ambig = int(first > 0 and not o[ALL_OK] and op >= limit)
                            if not filled and scene != 2:
                                cancel = 1
                        else:
                            filled = False
                        if filled:
                            paid = first
                        elif typ == 5 or scene != 2:
                            attempted = int(
                                visible(watch, o, ref, op, up, 0.0, 0.0, 0.0)
                            )
                            if attempted:
                                limit = reserve = restore
                                absent = int(not proof)
                                if (
                                    may_close
                                    and down <= cl < limit
                                    and down <= op <= up
                                ):
                                    paid = cl
                                    fill = 1
                                contact = int(cl == limit)
                    else:
                        paid = first
                    if paid > 0:
                        verify = int(not fill and not verified and op < limit)
                        if share[src] > 0:
                            # 两张买单在盘前分别按其各自限价预留股数，第二档比第一档再低 50 基点。
                            second, fill2 = pay(
                                ref,
                                op,
                                o[OPEN_H] if patch and o[OPEN_H] else hi_px,
                                lo_px,
                                up,
                                down,
                                cap - 50,
                                verified,
                                0,
                                0,
                            )
                            size1 = (1.0 - share[src]) / reserve
                            size2 = share[src] / second if fill2 else 0.0
                            amount = size1 * first + size2 * fill2
                            paid = amount / (size1 + size2)
                            budget = cash * fraction * amount
                        else:
                            budget = cash * fraction * paid / reserve
                        cost = peak = paid * 0.01 * fac
                        units = budget / cost
                        cash -= budget
                        lot = src
                        identity = sid
                        bought = 1
                        due = -1
                        cause = 0
                pending = -1
            else:
                if h < 2:
                    raise ValueError("买入当天不可卖出")
                pending_sale = 0 <= due <= t
                first_sale = due == t
                early = (
                    due < 0 and ((typ == 2 and h == p[src, 2]) or typ == 6) and active
                )
                if pending_sale:
                    elapsed = t - due
                # 早卖在 14:45 观察点决定。晚卖和取消再报均在前一收盘已锁定。
                early = early and visible(watch, o, ref, op, up, cost, mark, peak)
                chosen = (first_sale and typ in (1, 3) and active) or early
                if typ >= 7:
                    # 仅限到期。7 只在第一天尝试，8 在第二天收盘撤换，9 还要满足盘中风险条件。
                    # 10 不撤单，作为与独立账本逐行核对的两日限价对照。
                    chosen = (
                        active
                        and cause == 1
                        and pending_sale
                        and elapsed < (1 if typ == 7 else 2)
                    )
                if chosen:
                    action = typ
                    affected = 1
                if (pending_sale or early) and ok:
                    to_call = chosen and typ in (1, 2, 6)
                    if not to_call:
                        limit = price(
                            1 if chosen else 0, bp, 1, 0, 0, cost, mark, ref, down, up
                        )
                        first = sell(q, limit, verified, 0, 0, False)
                        if first and patch and o[OPEN_L] and op > limit:
                            first = max(limit, o[OPEN_L])
                        request_cancel = (
                            typ in (3, 7)
                            or (typ == 8 and elapsed == 1)
                            or (
                                typ == 9
                                and visible(watch, o, ref, op, up, cost, mark, peak)
                            )
                        )
                        if chosen and request_cancel:
                            ambig = int(first > 0 and op <= limit and not o[ALL_OK])
                            prev_high = (
                                o[UNTIL]
                                if scene == 3
                                else o[HIGH]
                                if scene == 9
                                else o[AMAX]
                            )
                            success = op > limit or prev_high > limit or scene == 2
                            if first > 0 and success:
                                out = first
                            elif scene != 2:
                                cancel = 1
                                to_call = True
                        else:
                            out = first
                        if out:
                            instant = int(op > limit)
                            verify = int(not verified and op > limit)
                    if to_call:
                        attempted = 1
                        absent = int(not proof)
                        limit = down
                        can = q[10] or (q[11] and op == down and hi_px > down)
                        if can and may_close and down < cl <= up:
                            fill = 1
                            out = cl
                        contact = int(cl == down)
                    if out > 0:
                        reported = cause
                        sale = out * 0.01 * fac
                        cash += units * sale
                        gain = sale / cost - 1
                        side = int(identity < 0)
                        gains[side, totals[side] % 12] = 1 + gain
                        totals[side] += 1
                        win = int(gain > 1e-11)
                        sold = 1
                        lot = due = -1
                        identity = cause = 0
                    elif pending_sale or early:
                        deferred = 1
                        if early:
                            # 盘中提前退出一旦变成待卖，不能反悔，下一日继续原卖法。
                            due = t
                            cause = 3
                elif pending_sale:
                    deferred = 1
        value = 0.0
        if lot >= 0:
            held = 1
            mark = q[8]
            if mark <= 0 or not np.isfinite(mark):
                raise ValueError("盯市数据缺失")
            value = mark * units
            peak = max(peak, mark)
            if due < 0:
                mature = p[lot, 2]
                active = gate(
                    daily_gate, m[t], identity, t - lot, mature, cost, peak, q
                )
                if t - lot >= mature:
                    trigger = 1
                elif p[lot, 3] and mark <= peak * (1.0 - p[lot, 3] * 0.01 + 1e-11):
                    trigger = 2
                if trigger:
                    due = t + 1
                    cause = trigger
        nav = cash + value
        if cash < -1e-10 or not np.isfinite(nav) or nav <= 0:
            raise ValueError("现金或复利异常")
        highwater = max(highwater, nav)
        signal = 0
        if lot < 0:
            veto = int(p[t, 9])
            if p[t, 0]:
                signal = int(p[t, 0])
                side = int(signal < 0)
                mult = 1.0
                if totals[side] >= 12:
                    for i in range(totals[side] - 12, totals[side]):
                        mult *= gains[side, i % 12]
                fraction = p[t, 6] if mult < 1 - 1e-11 else p[t, 5]
                pending = t
                order = 1
                active = False
                if typ in (4, 5):
                    if daily_gate == 0:
                        active = True
                    elif abs(daily_gate) == 1:
                        active = (signal > 0) == (daily_gate == 1)
                    elif abs(daily_gate) >= 19:
                        value = m[t, abs(daily_gate) - 19]
                        active = np.isfinite(value) and (
                            (value >= 0) == (daily_gate > 0)
                        )
                    else:
                        raise ValueError("买入不能使用持仓条件")
        row = (
            nav,
            cash,
            1 - nav / highwater,
            float(sold),
            float(win),
            gain,
            float(held),
            float(order),
            float(veto),
            fraction if order else 0.0,
            float(bought),
            paid,
            float(trigger),
            float(limit),
            sale,
            float(sid),
            float(src),
            float(deferred),
            float(verify),
            float(signal),
        )
        detail = (
            float(action),
            float(attempted),
            float(fill),
            float(absent),
            float(ambig),
            float(contact),
            float(instant),
            float(elapsed),
            out,
            budget,
            minute_px,
            float(cancel),
            path,
            float(affected),
            float(reported),
        )
        for k in range(20):
            log[t - lo, k] = row[k]
        for k in range(15):
            log[t - lo, k + 20] = detail[k]
    return log


def replay(
    x, p, m, trace, policy=ORIGINAL, start=20200101, scene="cert", stop=None, share=None
):
    share = np.zeros(len(p)) if share is None else share
    assert len(share) == len(p) and np.min(share) >= 0 and np.max(share) < 1
    assert policy[0] not in (4, 5) or not share.any()
    lo = x.days.searchsorted(start)
    hi = x.days.searchsorted(stop) if stop else len(p)
    assert (
        20190101 <= start and lo < hi and len(p) == len(x.days) == len(m) == len(trace)
    )
    a = calc(
        x.days,
        x.bars,
        p,
        m,
        trace,
        lo,
        hi,
        np.asarray(policy, np.int64),
        SCENES.index(scene),
        share,
    )
    return pd.DataFrame(
        a, index=x.days[lo:hi].astype(int), columns=COLUMNS
    ).rename_axis("day")


def designs():
    d = {
        "v4": ORIGINAL,
        "close": (1, 0, 0, 0),
        "prior": (2, 0, 0, 0),
        "buy_close": (5, 0, 0, 0),
    }
    for k in (-100, -50, 0, 25, 50, 75, 100, 125, 150, 200, 300):
        d[f"replace_{k}"] = (3, k, 0, 0)
    for k in (-25, -50, -75, -100):
        d[f"restore_{k}"] = (4, k, 0, 0)
    for i in (*range(-12, 0), *range(1, 13)):
        d[f"observe_{i}"] = (2, 0, 0, i)
        d[f"protect_{i}"] = (6, 0, 0, i)
    for i in (
        1,
        2,
        3,
        4,
        8,
        10,
        11,
        13,
        15,
        18,
        19,
        20,
        22,
        23,
        24,
        26,
        28,
        29,
        30,
        31,
        33,
    ):
        for g in (i, -i):
            d[f"close_if_{g}"] = (1, 0, g, 0)
            d[f"prior_if_{g}"] = (2, 0, g, 0)
            for k in (0, 50, 100):
                d[f"replace_{k}_if_{g}"] = (3, k, g, 0)
    return d


def info(f):
    return dict(
        **marked(f),
        **{
            c: int(f[c].sum())
            for c in "affected attempted call_fill absent ambig contact cancel".split()
        },
    )


def evaluate():
    x = read()
    trace, coverage, code = build()
    assert code == STAMP
    write("minute_coverage", coverage)
    p, m = base(x), states(x)
    checks, results = [], []
    tests = designs()
    for start in (20190101, 20200101, 20220101, 20240101, DIRECT):
        for scene, mode in (
            ("cert", "matched"),
            ("open", "open"),
            ("direct", "direct"),
        ):
            a = replay(x, p, m, trace, ORIGINAL, start, scene)
            b = simulate(x, start=start, mode=mode, p=p, m=m)
            np.testing.assert_allclose(
                a[b.columns[:13]], b.iloc[:, :13], rtol=1e-10, atol=1e-11
            )
            np.testing.assert_allclose(a.sale, b.sale, rtol=1e-10, atol=1e-11)
            checks.append(
                dict(
                    start=start,
                    scene=scene,
                    days=len(a),
                    columns=14,
                    nav_error=max(abs(a.nav - b.nav)),
                )
            )
        for label, policy in tests.items():
            f = replay(x, p, m, trace, policy, start)
            results.append(
                dict(
                    label=label,
                    start=start,
                    kind=policy[0],
                    bp=policy[1],
                    gate=policy[2],
                    watch=policy[3],
                    **info(f),
                )
            )
    write("clock_alignment", checks)
    z = write("auction", results)
    subset = z[(z.start == 20200101) & (z.gate == 0) & (z.watch == 0)]
    print(
        subset[
            [
                "label",
                "w",
                "n",
                "gain",
                "dd",
                "affected",
                "attempted",
                "call_fill",
                "absent",
                "ambig",
                "deferred",
            ]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    evaluate()
