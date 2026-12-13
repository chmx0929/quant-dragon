"""只针对事后出现的买卖联动，检验阈值、入场与退出贡献以及更简单的替代解释。"""

from __future__ import annotations

from itertools import product
from math import sqrt
import numpy as np
import pandas as pd
from numba import njit

from research.concept_roles.rotation.common import (
    END,
    POOLS,
    COST,
    PERIODS,
    window,
    panel,
)
from . import study, portfolio, policy, group, integrity
from .capture import LENGTH, DEST

KINDS = (
    "leader",
    "anchor",
    "flex",
    "followers",
    "all",
    "union",
    "noncore",
    "any_core",
    "market",
)
TARGET = "either"


@njit(cache=True)
def segments(ids, rel, cols, masks, times, invalid, state, ret):
    """不依赖主实验的标志位，从当时可交易的同行恢复每一组的均值、样本量和下跌家数。"""
    n = len(state)
    out = np.zeros((len(ids), LENGTH + 1, 9, 3))
    market = np.zeros((n, 3))
    for t in range(n):
        for j in range(state.shape[1]):
            if state[t, j]:
                market[t, 0] += 1
                market[t, 1] += int(ret[t, j] < -1e-10)
                market[t, 2] += ret[t, j]
    for i in range(len(ids)):
        t, own = ids[i]
        event = rel[i, 0]
        for off in range(min(LENGTH + 1, n - t)):
            d = t + off
            out[i, off, 8] = market[d]
            if state[d, own]:
                out[i, off, 8, 0] -= 1
                out[i, off, 8, 1] -= int(ret[d, own] < -1e-10)
                out[i, off, 8, 2] -= ret[d, own]
            if event >= 0 and times[event] <= d:
                for a in range(cols.shape[1]):
                    j = cols[event, a]
                    if j < 0:
                        break
                    if own == j or not state[d, j] or invalid[d, j] >= times[event]:
                        continue
                    role = masks[event, a]
                    for k in range(8):
                        if k < 4 and not role & (1 << k):
                            continue
                        if k == 5 and not role & 12:
                            continue
                        if k == 6 and role:
                            continue
                        if k == 7 and not role:
                            continue
                        out[i, off, k, 0] += 1
                        out[i, off, k, 1] += int(ret[d, j] < -1e-10)
                        out[i, off, k, 2] += ret[d, j]
            for k in range(9):
                if out[i, off, k, 0]:
                    out[i, off, k, 2] /= out[i, off, k, 0]
    return out


def observation(x, relation=None):
    r = x.reg
    return segments(
        x.ids,
        x.obs.rel if relation is None else relation,
        r.cols,
        r.mask,
        r.times,
        r.invalid,
        group.prices(x.p),
        x.p.ret,
    )


def weakness(v, which=TARGET, minimum=2, down=0.6, fall=0.01):
    def one(idx):
        n = v[:, :, idx, 0]
        return (
            (n >= minimum)
            & (v[:, :, idx, 1] >= down * n - 1e-10)
            & (v[:, :, idx, 2] <= -fall + 1e-10)
        )

    if which == "either":
        return one(2) | one(3)
    if which == "both":
        return one(2) & one(3)
    if which == "never":
        return np.zeros(v.shape[:2], bool)
    return one(KINDS.index(which))


@njit(cache=True)
def trigger(ids, flags, close, suppress, ordinary, trail, hold, method):
    """复算无延迟退出。method 0 用卖点 19，1 只加走弱，2 不允许情绪豁免，3 走弱也豁免。"""
    n = len(close)
    cue = np.full(len(ids), n, np.int32)
    reason = np.zeros(len(ids), np.int32)
    for i in range(len(ids)):
        t, j = ids[i]
        peak = 0.0
        for d in range(t + 1, min(n, t + 1 + LENGTH)):
            age = d - t
            px = close[d, j]
            if np.isfinite(px):
                peak = max(peak, px)
            protect = suppress[d, j] and method != 2
            code = 0
            if not protect:
                if peak > 0 and px <= peak * (1 - trail) + 1e-10:
                    code = 2
                elif age >= hold:
                    code = 3
                elif method == 1 and ordinary[d, j] > 0:
                    code = 1
            if not code and flags[i, age] and not (protect and method == 3):
                code = 4
            if code:
                cue[i] = d
                reason[i] = code
                break
    return cue, reason


def tune_exit(x, assets, flags, trail=0.05, hold=4, method=0):
    return trigger(
        x.ids, flags, x.p.adj, assets.suppress, assets.masks, trail, hold, method
    )


def first(x, low=6.0, high=9.5):
    plan = np.full(len(x.p.days), -1, np.int32)
    for i, (day, _) in enumerate(x.ids):
        if low < x.pct[i] <= high and plan[day] < 0:
            plan[day] = i
    return plan


def account_data(x, plan, gap, dates, quotes=None):
    why = dates[1][:, None, None]
    cue = dates[0][:, None, None]
    threshold = np.full((len(x.ids), 1), gap, np.int32)
    return (
        x.items[0] if quotes is None else quotes,
        x.ids,
        x.pct,
        plan[None, :],
        threshold,
        cue,
        why,
        policy.DELAY,
    )


def evaluate(x, plan, dates, gap=300, quotes=None):
    data = account_data(x, plan, gap, dates, quotes)
    blank = np.empty((0, 0))
    m = {}
    for key in ("full", "train", "screen", "review", "short", "stress"):
        cost = COST + (0.003 if key == "stress" else 0.0)
        a, b = window(x.p, *PERIODS["full" if key == "stress" else key])
        vals = portfolio.account(
            data, 0, 0, 0, a, b, sqrt(1 - cost), False, blank, blank
        )
        m.update({key + "_" + k: v for k, v in zip(portfolio.FIELDS, vals)})
        m[key + "_win"] = vals[3] / max(1.0, vals[2])
    return m


def verify_target(x, assets, observed):
    flags = weakness(observed)
    actual = x.obs.flags[:, : flags.shape[1]] & policy.WEAK != 0
    if not np.array_equal(flags, actual):
        raise ValueError("组内走弱不一致")
    good = x.items[0][x.ids[:, 0] + 1, x.ids[:, 1], 4] < 950
    dates = tune_exit(x, assets, flags)
    if not np.array_equal(dates[0][good], x.cue[good, 0, 19]):
        raise ValueError("退出不一致")
    a = portfolio.tests_for(x, [(0, 25, 19)])[0, 0]
    if not np.array_equal(first(x), x.plan[a]):
        raise ValueError("初选有误")
    record = evaluate(x, first(x), dates)
    base = (
        study.grid(x.mode, x.source).query("pool==0 and buy==25 and sell==19").iloc[0]
    )
    if any(abs(record[k] - base[k]) > 1e-8 for k in record if k in base):
        raise ValueError("账户结果与原网格不符")
    return dates


def role_sensitivity(x, assets, v):
    case = dict(mode=x.mode, source=x.source)
    plan = first(x)
    rows = []
    r = x.reg
    # 最近普通成员对照不做角色优先，以区分“找同一批股票”和“只有角色有效”。
    last = group.relations(
        r.cols, np.zeros_like(r.mask), r.times, r.invalid, x.ids, 1, 120
    )
    untagged = observation(x, last)
    for reg, a in (("original", v), ("latest", untagged)):
        for rule in [*KINDS, "either", "both", "never"]:
            for method in (0, 1):
                dates = tune_exit(x, assets, weakness(a, rule), method=method)
                rows.append(
                    dict(
                        **case,
                        link=reg,
                        rule=rule,
                        method=method,
                        **evaluate(x, plan, dates),
                    )
                )
    return rows


def boundaries(x, a, observed, original):
    case = dict(mode=x.mode, source=x.source)
    sweep = []
    for low, high, gap in product(
        (4.5, 5, 5.5, 6, 6.5, 7),
        (8.5, 9.0, 9.25, 9.5, 9.75, 10.0, 12.0),
        (0, 100, 200, 250, 300, 350, 400, 500, 950),
    ):
        if x.mode != "standard" and low < 6.0:
            continue
        plan = first(x, low, high)
        for kind, choice in (
            ("weak", original),
            ("P01", (x.cue[:, 0, 0], x.cause[:, 0, 0])),
            ("trail", (x.cue[:, 0, 39], x.cause[:, 0, 39])),
        ):
            sweep.append(
                dict(
                    **case,
                    buy_low=low,
                    buy_high=high,
                    gap=gap,
                    kind=kind,
                    **evaluate(x, plan, choice, gap),
                )
            )
    exits = []
    plan = first(x)
    for n, down, fall in product(
        (1, 2, 3), (0.5, 0.6, 2 / 3, 0.75), (0.005, 0.0075, 0.01, 0.0125, 0.015, 0.02)
    ):
        w = weakness(observed, TARGET, n, down, fall)
        for trail, hold in product((0.03, 0.04, 0.05, 0.06, 0.07), (2, 3, 4, 5, 6)):
            dates = tune_exit(x, a, w, trail=trail, hold=hold)
            exits.append(
                dict(
                    **case,
                    minimum=n,
                    decline_fraction=down,
                    fall=fall,
                    trail=trail,
                    hold=hold,
                    **evaluate(x, plan, dates),
                )
            )
    return sweep, exits


def execution(x, a, v, original):
    """价格限额、额外等待、情绪持有、涨停买入排除线和成交不确定性。"""
    result = []
    plan = first(x)

    def add(name, d=original, gap=300, quotes=None):
        result.append(
            dict(
                mode=x.mode,
                source=x.source,
                test=name,
                **evaluate(x, plan, d, gap, quotes),
            )
        )

    add("original")
    add("p01", (x.cue[:, 0, 0], x.cause[:, 0, 0]))
    for name, method in (("add_weak", 1), ("ignore_hold", 2), ("keep_hold", 3)):
        add(name, tune_exit(x, a, weakness(v), method=method))
    # 既不使用未来交易日判断信号，也不把受阻时的备选股换进来。
    for kind in (
        "lower_open",
        "strict_gap_tick",
        "sell_extra_tick",
        "one_tick_both",
        "limit_size",
    ):
        quotes = x.items[0].copy()
        d = x.ids[:, 0] + 1
        j = x.ids[:, 1]
        p = x.p
        if kind == "lower_open":
            quotes[d, j, 4] = np.where(
                p.open[d, j] <= p.floor[d, j] + 1e-8, 99999, quotes[d, j, 4]
            )
        if kind == "strict_gap_tick":
            cent = np.rint(p.open[d, j] * 100)
            ref = np.rint(p.pre_close[d, j] * 100)
            limit = np.ceil(ref * 103 / 100) - 1
            quotes[d, j, 4] = np.where(cent >= limit, 99999, quotes[d, j, 4])
        if kind in ("sell_extra_tick", "one_tick_both"):
            sellable = quotes[:, :, 0] > 0
            quotes[:, :, 0][sellable] -= 0.01 * p.factor[sellable]
            if kind == "one_tick_both":
                quotes[d, j, 1] += 0.01 * p.factor[d, j]
        if kind == "limit_size":
            # 限价委托按预算和委托上界预定股数。独立记账，不用开盘价反推可委托数量。
            result.append(
                dict(
                    mode=x.mode,
                    source=x.source,
                    test=kind,
                    **fixed_budget(x, plan, original),
                )
            )
        else:
            add(kind, quotes=quotes)
        del quotes
    return result


@njit(cache=True)
def cash_limit(bars, ids, plan, cue, raw, ref, begin, end, side):
    cash = 1.0
    peak = 1.0
    dd = 0.0
    units = spent = 0.0
    hold = -1
    sold = wins = 0
    bid = j = -1
    waiting = False
    for t in range(begin, end):
        if hold >= 0 and (waiting or bars[t, j, 3] < 0):
            if bars[t, j, 0] > 0 or bars[t, j, 3] < 0:
                value = units * bars[t, j, 0] if bars[t, j, 3] >= 0 else 0.0
                cash += value * side
                wins += int(value * side > spent + 1e-12)
                sold += 1
                hold = -1
                waiting = False
        if bid >= 0:
            j = ids[bid, 1]
            if bars[t, j, 4] < 300:
                bound = np.ceil(round(ref[t, j] * 100) * 103 / 100) - 1
                spent = cash * round(raw[t, j] * 100) / bound
                if spent > cash + 1e-8:
                    raise ValueError("超出预算")
                units = spent * side / bars[t, j, 1]
                cash -= spent
                hold = bid
            bid = -1
        nav = cash
        if hold >= 0:
            nav += units * bars[t, j, 2]
            waiting = waiting or t == cue[hold]
        else:
            if t + 1 < end and cash > 0:
                bid = plan[t]
        peak = max(peak, nav)
        dd = max(dd, 1 - nav / peak)
    return nav - 1, dd, sold, wins


def fixed_budget(x, plan, dates):
    m = {}
    for phase in (*PERIODS, "stress"):
        fees = COST + (0.003 if phase == "stress" else 0)
        indices = window(x.p, *PERIODS["full" if phase == "stress" else phase])
        result = cash_limit(
            x.items[0],
            x.ids,
            plan,
            dates[0],
            x.p.open,
            x.p.pre_close,
            *indices,
            sqrt(1 - fees),
        )
        for key, v in zip(("total", "dd", "closed", "wins"), result):
            m[phase + "_" + key] = v
        m[phase + "_win"] = result[-1] / max(1, result[-2])
    return m


def main():
    study.check_lock()
    p = panel(END)
    a = portfolio.make_inputs(p, END)
    outs = {"alternatives": [], "entry": [], "exit": [], "risk": []}
    for source in POOLS:
        reg = group.registry(p, source)
        for mode in integrity.MODES:
            x = portfolio.setup(p, a, reg, mode)
            v = observation(x)
            original = verify_target(x, a, v)
            outs["alternatives"] += role_sensitivity(x, a, v)
            outs["risk"] += execution(x, a, v, original)
            b, s = boundaries(x, a, v, original)
            outs["entry"] += b
            outs["exit"] += s
            print(source, mode, len(b), len(s), flush=True)
    for stem, rows in outs.items():
        d = pd.DataFrame(rows)
        d.to_csv(
            DEST / f"stress_{stem}.csv",
            encoding="utf-8-sig",
            index=False,
            float_format="%.9f",
        )


if __name__ == "__main__":
    main()
