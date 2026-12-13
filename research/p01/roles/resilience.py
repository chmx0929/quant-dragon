"""同日打乱排名、固定同群随机角色、错过开盘。单仓及三仓使用相同样本日冲击。"""

from __future__ import annotations

import argparse
import numpy as np
import pandas as pd
from numba import njit

from research.concept_roles.rotation.common import (
    END,
    POOLS,
    PERIODS,
    SIDE,
    panel,
    window,
)
from . import allocation, group, portfolio, placebo, stress, substitution, study, policy
from .capture import DEST

FOLDER = DEST / "resilience"
SEED = 20261211


@njit(cache=True)
def simulate(signals, ids, bars, cue, slots, gap, start, stop, buy_skip, sell_skip):
    """按已排好序的信号恢复每日计划，不使用任何日期之后的可成交性做今天的排序。"""
    orders = np.full(slots, -1, np.int32)
    amounts = np.zeros(slots)
    qty = np.zeros(slots)
    pending = np.zeros(slots, np.bool_)
    cash = high = nav = 1.0
    dd = 0.0
    won = closed = miss = late = 0
    for d in range(start, stop):
        for k in range(slots):
            i = orders[k]
            if i < 0:
                continue
            j = ids[i, 1]
            if qty[k] > 0:
                gone = bars[d, j, 3] < 0.0
                if not gone and not pending[k]:
                    continue
                if not gone and (bars[d, j, 0] <= 0.0 or sell_skip[d]):
                    late += 1
                    continue
                value = 0.0 if gone else bars[d, j, 0] * SIDE * qty[k]
                cash += value
                closed += 1
                won += int(value > amounts[k] + 1e-12)
                orders[k] = -1
                pending[k] = False
                qty[k] = 0.0
            else:
                if bars[d, j, 4] >= gap or buy_skip[d]:
                    orders[k] = -1
                    miss += 1
                else:
                    cash -= amounts[k]
                    if cash < -1e-9:
                        raise ValueError("超出预留现金")
                    cash = max(0.0, cash)
                    qty[k] = amounts[k] * SIDE / bars[d, j, 1]
        nav = cash
        free = 0
        for k in range(slots):
            i = orders[k]
            if i < 0:
                free += 1
                continue
            j = ids[i, 1]
            nav += bars[d, j, 2] * qty[k]
            if d == cue[i]:
                pending[k] = True
        high = max(high, nav)
        dd = max(dd, 1 - nav / high)
        if d + 1 >= stop or free == 0 or cash <= 1e-10:
            continue
        amount = min(nav / slots, cash / free)
        for i in signals[d]:
            if i < 0 or free == 0:
                break
            j = ids[i, 1]
            duplicate = False
            slot = -1
            for k in range(slots):
                if orders[k] >= 0:
                    if ids[orders[k], 1] == j:
                        duplicate = True
                elif slot < 0:
                    slot = k
            if not duplicate:
                if slot < 0:
                    raise ValueError("没有可用名额")
                orders[slot] = i
                amounts[slot] = amount
                free -= 1
    return nav - 1, dd, closed, won, won / max(1.0, closed), miss, late


def matrix(p, offers):
    k = max(map(len, offers))
    if k < 1 or len(offers) != len(p.days):
        raise ValueError("缺少按日排序的买单")
    a = np.full((len(p.days), k), -1, np.int32)
    for i, signals in enumerate(offers):
        a[i, : len(signals)] = [idx for idx, _ in signals]
    return a


@njit(cache=True)
def reorder(book, seed):
    np.random.seed(seed)
    output = book.copy()
    for k in range(len(book)):
        for i in range(1, book.shape[1]):
            if book[k, i] < 0:
                break
            j = np.random.randint(0, i + 1)
            output[k, i], output[k, j] = output[k, j], output[k, i]
    return output


def permutations(x, a, trials):
    r = x.reg
    state = group.prices(x.p)
    for draw in range(trials):
        rand = placebo.permute(r.mask, r.cols, 701219 + draw)
        f = group.behavior(
            x.ids, x.obs.rel, r.cols, rand, r.times, r.invalid, state, x.p.ret, 2, 0.01
        )[0]
        yield draw, stress.tune_exit(x, a, (f & policy.WEAK) != 0)[0]


def analyze(x, offers, kind, a, n, prefix=""):
    """所有扰动重新算账户。原账户同时与此前保留的真实逐日账本逐项校验。"""
    low, _, gap, code = allocation.STRATEGIES[kind]
    name = prefix + kind
    cases = []
    prices = x.items[0]
    picks = matrix(x.p, offers)
    no = np.zeros(len(picks), np.bool_)
    base = x.cue[:, 0, code]
    definitions = {k: window(x.p, *PERIODS[k]) for k in ("full", "review")}

    def add(label, trial, book=picks, cue=base, b=no, s=no):
        for slots in (1, 3):
            for key, period in definitions.items():
                vals = simulate(book, x.ids, prices, cue, slots, gap, *period, b, s)
                if label == "observed":
                    actual = allocation.run(
                        x, kind, offers, slots, 1.0, *period
                    ).metrics(name)
                    for i, field in enumerate(
                        ("total", "dd", "closed", "wins", "win", "missed", "delayed")
                    ):
                        if (
                            abs(
                                vals[i] * (100 if i in (0, 1, 4) else 1) - actual[field]
                            )
                            > 1e-7
                        ):
                            raise ValueError(
                                f"账户未还原 {field} {name} {vals} {actual}"
                            )
                cases.append((x.source, name, slots, key, label, trial, *vals))

    add("observed", 0)
    for i in range(n):
        # 以交易日为单位的共同向量，把交易端不可用与个股涨跌停区分开。
        p = np.random.default_rng(SEED + i).random(len(picks))
        add("order", i, book=reorder(picks, SEED + i))
        for chance in (5, 10, 20):
            missing = p < chance / 100
            add(f"lost_{chance}", i, b=missing, s=missing)
            if chance == 10:
                add("buy_lost", i, b=missing)
                add("sell_lost", i, s=missing)
    if kind == "linked":
        for j, cue in permutations(x, a, n):
            add("role", j, cue=cue)
    return cases


def stats(df):
    rows = []
    for keys, part in df.groupby(["source", "method", "slots", "period"]):
        base = part[part.test == "observed"].iloc[0]
        for what, d in part[part.test != "observed"].groupby("test"):
            rows.append(
                dict(
                    source=keys[0],
                    method=keys[1],
                    slots=keys[2],
                    period=keys[3],
                    test=what,
                    trials=len(d),
                    original=base.total,
                    win=base.win,
                    dd=base.dd,
                    total_median=d.total.median(),
                    total_p05=d.total.quantile(0.05),
                    total_p95=d.total.quantile(0.95),
                    win_median=d.win.median(),
                    dd_median=d.dd.median(),
                    dd_p95=d.dd.quantile(0.95),
                    at_least=int((d.total >= base.total - 1e-9).sum()),
                    fraction=float((d.total >= base.total - 1e-9).mean()),
                    losing=float((d.total < 0).mean()),
                )
            )
    return pd.DataFrame(rows)


def main(n):
    study.check_lock()
    FOLDER.mkdir(exist_ok=True)
    p = panel(END)
    a = portfolio.make_inputs(p, END)
    results = []
    for src in POOLS:
        r = group.registry(p, src)
        x = portfolio.setup(p, a, r, "standard")
        for k in ("p01", "entry", "linked") if src == "peer" else ("linked",):
            results.extend(analyze(x, allocation.lists(x, k), k, a, n))
            print(src, k, len(results), flush=True)
        y, z = substitution.reconstruct.inputs(p, a, r, False)
        trader = substitution.trader(y, z)
        for k in ("entry", "linked"):
            results.extend(
                analyze(
                    trader,
                    substitution.choices(trader, k),
                    k,
                    y.asset,
                    n,
                    prefix="strong-",
                )
            )
            print(src, "strong", k, len(results), flush=True)
    d = pd.DataFrame(
        results,
        columns="source method slots period test draw total dd closed wins win missed delayed".split(),
    )
    # 单仓打乱与第一轮同种子、独立账户实现逐个对齐。
    existing = pd.read_parquet(DEST / "frontier/random.parquet")
    for src in POOLS:
        left = d[
            (d.source == src)
            & (d.method == "linked")
            & (d.test == "role")
            & (d.period == "full")
            & (d.slots == 1)
        ]
        right = existing[
            (existing.source == src)
            & (existing.low == 5.5)
            & (existing.test == "fixed")
        ]
        check = left.merge(right, on="draw", validate="one_to_one")
        if not len(check) or not np.allclose(
            check.total, check.full_total, rtol=0.0, atol=1e-9
        ):
            raise ValueError("随机化与第一轮模拟不一致")
    d.to_parquet(FOLDER / "trials.parquet", index=False)
    stats(d).to_csv(FOLDER / "summary.csv", encoding="utf-8-sig", index=False)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--n", type=int, default=800)
    main(cli.parse_args().n)
