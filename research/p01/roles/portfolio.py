"""盘后一次决策，单仓逐日推进。延迟确认在观察日收盘判定，卖出受阻后持续待卖。"""

from __future__ import annotations

from math import sqrt
from types import SimpleNamespace

import numpy as np
import pandas as pd
from numba import njit, prange

from research.concept_roles.rotation import features
from research.concept_roles.rotation.common import OUT, END, COST, read, digest
from research.concept_roles.rotation.stats import Result

from .capture import DEST
from . import group, policy

FIELDS = (
    "total",
    "dd",
    "closed",
    "wins",
    "drop3",
    "exposure",
    "missed",
    "delayed",
    "end_open",
    "plans",
    "rejected",
    "role_exits",
    "extra_buys",
    "entry_signal_days",
)
STATES = (
    "day",
    "nav",
    "cash",
    "positions",
    "bids",
    "pending",
    "buys",
    "sells",
    "missed",
    "delayed",
    "watch",
)
LOTS = (
    "idx",
    "confirm",
    "cap",
    "entry",
    "exit_signal",
    "exit",
    "why",
    "spent",
    "value",
    "status",
)
STATUS = ("观察中", "确认失败", "待开盘", "开盘放弃", "持有", "已平仓", "退市归零")


def make_inputs(p, until):
    if until != p.days[-1]:
        raise ValueError("日期不符")
    meta = read(DEST / f"flags_{until}.json")
    path = DEST / f"flags_{until}.parquet"
    if (
        digest(path) != meta["sha256"]
        or digest(DEST / f"wide_{until}.json") != meta["candidates"]
    ):
        raise ValueError("卖点或候选版本不符")
    df = pd.read_parquet(path)
    if df.duplicated(["day", "code"]).any():
        raise ValueError("重复日卖点")
    masks = np.full(p.valid.shape, -1, np.int16)
    suppress = np.zeros_like(p.valid)
    ix = df.day.map(p.pos).to_numpy(), df.code.map(p.col).to_numpy()
    masks[ix] = df["mask"].to_numpy()
    suppress[ix] = df.hold.to_numpy()
    bars = features.prices(p)
    # 可卖开盘、可比开盘、盯市、证券状态、原价判定的开盘涨幅基点
    quotes = bars[:, :, [0, 1, 2, 3, 8]].copy(order="C")
    bad = (p.close <= p.floor + 1e-8) & p.bounded
    risks = (features.rolling(bad.astype(float), 3, "sum") >= 2) | (p.close < 3.0)
    return SimpleNamespace(masks=masks, suppress=suppress, q=quotes, risks=risks)


def signals_for(p, mode):
    if mode == "standard":
        data = read(DEST / f"wide_{p.days[-1]}.json")
    else:
        data = read(OUT / f"lots_{mode}_{END}.json")
    rows = [s for s in data["signals"] if s["buy_day"] <= p.days[-1]]
    rows.sort(key=lambda v: (v["day"], *[-x for x in v["rank"]]))
    ids = np.array([(p.pos[s["day"]], p.col[s["code"]]) for s in rows], np.int32)
    pct = np.array([v["pct"] for v in rows], float)
    return rows, ids, pct


def setup(p, assets, reg, mode, delay=1, max_age=120, minimum=2, fall=0.01):
    rows, ids, pct = signals_for(p, mode)
    obs = group.context(p, reg, ids, delay, max_age, minimum, fall)
    pairs = np.array(policy.choices(mode), np.int32)
    plan = policy.plans(
        pairs, ids, pct, obs.rel, obs.flags, obs.flow, assets.risks, len(p.days)
    )
    confirm = policy.decisions(
        ids, obs.flags, p.mark, p.aopen, p.adj, p.valid, policy.DELAY
    )
    cue, cause = policy.sell_dates(
        ids,
        obs.flags,
        assets.masks,
        assets.suppress,
        mode == "market",
        assets.q[:, :, 4],
        p.aopen,
        p.adj,
        p.close < p.open,
    )
    items = (assets.q, ids, pct, plan, confirm, cue, cause, policy.DELAY)
    return SimpleNamespace(
        p=p,
        source=reg.source,
        reg=reg,
        mode=mode,
        rows=rows,
        ids=ids,
        pct=pct,
        obs=obs,
        pairs=pairs,
        plan=plan,
        confirm=confirm,
        cue=cue,
        cause=cause,
        items=items,
    )


@njit(cache=True)
def account(items, rank, buy, sell, left, right, side, details, trace, tx):
    quotes, signals, pct, plan, confirm, cue, why, delays = items
    lag = delays[buy]
    cash = nav = peak = 1.0
    draw = 0.0
    first = second = third = 1.0
    qty = spent = 0.0
    hold = watch = bid = j = -1
    pending = False
    closed = wins = exposure = missed = delayed = orders = rejected = role_exits = (
        extra
    ) = proposed = 0
    threshold = 0
    for d in range(left, right):
        got = sold = late = miss = 0
        if hold >= 0 and (pending or quotes[d, j, 3] < 0):
            px = quotes[d, j, 0]
            gone = quotes[d, j, 3] < 0
            if not gone and px <= 0:
                delayed += 1
                late = 1
            else:
                cash = 0.0 if gone else qty * px * side
                growth = cash / spent
                if growth > first:
                    first, second, third = growth, first, second
                elif growth > second:
                    second, third = growth, second
                elif growth > third:
                    third = growth
                closed += 1
                wins += int(growth > 1.0 + 1e-12)
                if details:
                    tx[orders - 1, 5] = d
                    tx[orders - 1, 8] = cash
                    tx[orders - 1, 9] = 6 if gone else 5
                hold = -1
                pending = False
                sold = 1
        if bid >= 0:
            if hold >= 0 or sold:
                raise ValueError("禁止同开盘换仓")
            j = signals[bid, 1]
            if quotes[d, j, 4] < threshold:
                spent = cash
                qty = spent * side / quotes[d, j, 1]
                cash = 0.0
                hold = bid
                got = 1
                extra += int(pct[bid] <= 6.0)
                if details:
                    tx[orders - 1, 3] = d
                    tx[orders - 1, 7] = spent
                    tx[orders - 1, 9] = 4
            else:
                missed += 1
                miss = 1
                if details:
                    tx[orders - 1, 9] = 3
            bid = -1
        nav = cash
        if hold >= 0:
            exposure += 1
            nav = qty * quotes[d, j, 2]
            if details:
                tx[orders - 1, 8] = nav
            if not pending and d == cue[hold, lag, sell]:
                pending = True
                cause = why[hold, lag, sell]
                role_exits += int(cause in (4, 5))
                if details:
                    tx[orders - 1, 4] = d
                    tx[orders - 1, 6] = cause
        peak = max(peak, nav)
        draw = max(draw, 1.0 - nav / peak)
        # 只在确认日收盘读取走势。当日确认未通过，允许评估当日新信号。
        if watch >= 0 and d == signals[watch, 0] + lag:
            threshold = confirm[watch, buy]
            if details:
                tx[orders - 1, 1] = d
                tx[orders - 1, 2] = threshold
            if threshold > -99999:
                bid = watch
                if details:
                    tx[orders - 1, 9] = 2
            else:
                rejected += 1
                if details:
                    tx[orders - 1, 9] = 1
            watch = -1
        if hold < 0 and watch < 0 and bid < 0 and d + 1 < right and cash > 0:
            choice = plan[rank, d]
            if choice >= 0:
                proposed += 1
                if details:
                    tx[orders, 0] = choice
                    tx[orders, 9] = 0
                orders += 1
                if lag:
                    watch = choice
                else:
                    threshold = confirm[choice, buy]
                    if threshold <= -99999:
                        raise ValueError("信号日不可用")
                    bid = choice
                    if details:
                        tx[orders - 1, 1] = d
                        tx[orders - 1, 2] = threshold
                        tx[orders - 1, 9] = 2
        if details:
            x = d - left
            trace[x, 0] = nav
            trace[x, 1] = cash
            trace[x, 2] = int(hold >= 0)
            trace[x, 3] = int(bid >= 0)
            trace[x, 4] = int(pending)
            trace[x, 5] = got
            trace[x, 6] = sold
            trace[x, 7] = miss
            trace[x, 8] = late
            trace[x, 9] = int(watch >= 0)
    return (
        nav - 1.0,
        draw,
        float(closed),
        float(wins),
        nav / (first * second * third) - 1.0,
        exposure / (right - left),
        float(missed),
        float(delayed),
        float(int(hold >= 0)),
        float(orders),
        float(rejected),
        float(role_exits),
        float(extra),
        float(proposed),
    )


@njit(cache=True, parallel=True)
def batch(items, tests, left, right, side):
    out = np.empty((len(tests), len(FIELDS)), np.float64)
    blank = np.empty((0, 0))
    for i in prange(len(tests)):
        idx, buy, sell = tests[i]
        result = account(items, idx, buy, sell, left, right, side, False, blank, blank)
        for k in range(len(FIELDS)):
            out[i, k] = result[k]
    return out


def tests_for(x, specs=None):
    """规格为 (候选、买点、卖点)。编译后第一列为候选与买点的联合下标。"""
    ranks = {tuple(row): k for k, row in enumerate(x.pairs)}
    if specs is None:
        specs = [(a, b, c) for a, b in x.pairs for c in range(policy.NUM_SELL)]
    return np.array([(ranks[a, b], b, c) for a, b, c in specs], np.int32)


def observed(x, idx, offset):
    code = x.obs.flags[idx, offset]
    return "|".join(k for k, bit in group.F.items() if code & bit)


def single(x, spec, left, right, cost=COST):
    rank, buy, sell = tests_for(x, [spec])[0]
    p = x.p
    trace = np.zeros((right - left, len(STATES) - 1))
    tx = np.full((right - left, len(LOTS)), -1.0)
    vals = account(
        x.items, rank, buy, sell, left, right, sqrt(1 - cost), True, trace, tx
    )
    df = pd.DataFrame(trace, columns=STATES[1:])
    df.insert(0, "day", p.days[left:right])
    df[list(STATES[3:])] = df[list(STATES[3:])].astype(int)
    details = []

    def date(d):
        return p.days[d] if d >= 0 else ""

    for line in tx:
        if line[0] < 0:
            break
        idx, confirm, cap, entry, cue, exit_, why, _, _, status = line.astype(int)
        spent, value = line[7:9]
        t, j = x.ids[idx]
        row = x.rows[idx]
        event, mask, age = x.obs.rel[idx]
        cause = policy.CAUSES[why] if why > 0 else ""
        if why in (4, 5, 6):
            cause += "/" + policy.SELLS[sell]
        details.append(
            dict(
                code=row["code"],
                j=j,
                signal=date(t),
                confirmed=date(confirm),
                entry=date(entry),
                exit_signal=date(cue),
                exit=date(exit_),
                sector=row["sector"],
                status=STATUS[status],
                reason=cause,
                action=why,
                cap_bp=cap if confirm >= 0 else None,
                wave=event,
                identity=max(0, mask),
                age=age,
                group_date=date(x.reg.times[event]) if event >= 0 else "",
                entry_flags=observed(x, idx, 0),
                confirm_flags=observed(x, idx, confirm - t) if confirm >= 0 else "",
                exit_flags=observed(x, idx, cue - t) if cue >= 0 else "",
                net=value / spent - 1 if exit_ >= 0 else np.nan,
                hold=exit_ - entry if exit_ >= 0 else np.nan,
                spent=spent if entry >= 0 else 0.0,
                value=value if entry >= 0 else 0.0,
                signal_pct=row["pct"],
                units=spent * sqrt(1 - cost) / p.aopen[entry, j] if entry >= 0 else 0.0,
                entry_raw=p.open[entry, j] if entry >= 0 else None,
                entry_factor=p.factor[entry, j] if entry >= 0 else None,
                exit_raw=p.open[exit_, j] if status == 5 else None,
                exit_factor=p.factor[exit_, j] if status == 5 else None,
                candidate=idx,
            )
        )
    orders = (
        pd.DataFrame(details)
        if details
        else pd.DataFrame(
            columns=[
                "code",
                "signal",
                "entry",
                "exit",
                "exit_signal",
                "net",
                "hold",
                "reason",
                "status",
                "candidate",
                "action",
            ]
        )
    )
    result = Result(df, orders)
    m = result.metrics("")
    if (
        m["closed"] != vals[2]
        or m["wins"] != vals[3]
        or abs(m["total"] * 0.01 - vals[0]) > 1e-9
        or abs(m["dd"] * 0.01 - vals[1]) > 1e-9
    ):
        raise ValueError("逐日与批量账户不符")
    return result


def describe(spec):
    a, b, c = map(int, spec)
    return " / ".join((policy.POOLS[a], policy.BUYS[b], policy.SELLS[c]))
