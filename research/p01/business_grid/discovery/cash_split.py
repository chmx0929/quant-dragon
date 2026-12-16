"""仅使用收盘可用现金，最多两个不同股票，同时成交不追加。"""

import argparse
from itertools import product
import json
from time import perf_counter

from numba import njit, prange
import numpy as np
import pandas as pd

from ..settings import require
from . import bank, guarded, period_bank as pb, rolling, smooth, utility
from .common import init, table, dump, digest

DIR = guarded.DIR / "cash_split"
FRACTIONS = (0.75, 2 / 3, 0.50, 0.55, 0.60, 0.65, 0.70, 0.80, 0.85, 0.90, 0.95, 1.0)
SPLITS = (0.50, 0.40, 0.60, 1 / 3, 2 / 3, 0.25, 0.75)


@njit(cache=True)
def distribute(cash, occupied, choice, portion, first):
    amounts = np.zeros(2)
    if choice[0] >= 0 and choice[1] >= 0:
        amounts[0] = cash * first
        amounts[1] = cash - amounts[0]
    elif choice[0] >= 0 or choice[1] >= 0:
        amounts[0 if choice[0] >= 0 else 1] = cash if occupied else cash * portion
    return amounts


@njit(cache=True)
def path(order, enabled, picks, sold, opening, mark, portions, first, start, stop):
    n = stop - start
    decisions = np.full((2, n), -1, np.int16)
    proposed = np.zeros((2, n))
    nav = np.ones(n)
    free = nav.copy()
    nclosed = np.zeros(n, np.int16)
    won = nclosed.copy()
    holding = np.full(2, -1, np.int32)
    exit_at = holding.copy()
    cost = np.zeros(2)
    units = cost.copy()
    cash = 1.0
    wins = closed = 0
    for t in range(start, stop):
        i = t - start
        if i:
            # 昨晚逐只确定金额。先验买单与旧仓卖出完全分开。
            spent = 0.0
            for k in range(2):
                rule = decisions[k, i - 1]
                if rule >= 0 and sold[rule, t - 1] >= 0:
                    stock = picks[rule, t - 1]
                    holding[k] = stock
                    principal = proposed[k, i - 1]
                    cost[k] = principal
                    units[k] = principal / opening[t, stock]
                    exit_at[k] = sold[rule, t - 1]
                    spent += principal
            cash -= spent
            if abs(cash) < 1e-13:
                cash = 0.0
        active = 0
        value = 0.0
        for k in range(2):
            j = holding[k]
            if j < 0:
                continue
            if exit_at[k] == t:
                proceeds = units[k] * opening[t, j]
                closed += 1
                wins += int(proceeds > cost[k] * (1.0 + 1e-12))
                cash += proceeds
                holding[k] = -1
            else:
                value += units[k] * mark[t, j]
                active += 1
        nav[i] = cash + value
        nclosed[i] = closed
        won[i] = wins
        free[i] = cash
        if cash <= 0 or active == 2:
            continue
        used = -1
        for k in range(2):
            r = order[k, t]
            if holding[k] >= 0 or r < 0 or not enabled[r, t]:
                continue
            j = picks[r, t]
            if j < 0 or j == used or j == holding[1 - k]:
                continue
            used = j
            decisions[k, i] = r
        assigned = distribute(cash, active, decisions[:, i], portions[t], first)
        proposed[0, i], proposed[1, i] = assigned[0], assigned[1]
    return nav, nclosed, won, free, decisions, proposed


@njit(parallel=True, cache=True)
def batch(plans, activation, picks, sold, opening, mark, budgets, rules, start, stop):
    result = np.empty((len(rules), 4))
    for i in prange(len(rules)):
        row = rules[i]
        j, s = int(row[0]), int(row[1])
        nav, n, w, _, _, _ = path(
            plans[j],
            activation[j],
            picks,
            sold,
            opening,
            mark,
            budgets[s],
            row[2],
            start,
            stop,
        )
        result[i, 0], result[i, 1], result[i, 2], result[i, 3] = rolling.stats(
            nav, n, w, 0, len(nav)
        )
    return result


def fractions(b):
    label = [dict(state="常量", on=q, off=q) for q in FRACTIONS]
    values = [np.full(b.size[1], q, float) for q in FRACTIONS]
    for name in b.states:
        hit = b.states[name].to_numpy()
        for low, high in ((0.5, 0.75), (0.5, 0.9), (2 / 3, 0.85), (0.6, 1.0)):
            for a, c in ((high, low), (low, high)):
                label.append(dict(state=name, on=a, off=c))
                values.append(np.where(hit, a, c))
    return pd.DataFrame(label).rename_axis("scheme").reset_index(), np.stack(values)


def roster(early=False):
    source = smooth.directory(early)
    note = json.loads((source / "audit.json").read_bytes())
    for k in ("schedule.npz", "layout.csv", "scores.parquet"):
        require(digest(source / k) == note["files"][k], "排程文件变化")
    q = pd.read_csv(source / "layout.csv").iloc[note["primary"]].reset_index(drop=True)
    with np.load(source / "schedule.npz") as z:
        return q, z["order"][q.group, :2], z["enabled"][q.gate], z["days"]


def independent(b, prior, flags, portion, weight, first, last):
    nav, n, w, free, decisions, budget = path(
        prior, flags, b.picks, b.sold, b.opening, b.mark, portion, weight, first, last
    )
    history = []
    tx = []
    name = np.full((2, last - first), -1, np.int16)
    for k in range(2):
        route = np.full(b.size[1], -1, np.int16)
        route[first:last] = decisions[k]
        h, o = b.recheck(route, first, last, True)
        require(np.array_equal(h.bids, decisions[k] >= 0), "重复提交")
        if len(o):
            offsets = o.t.to_numpy() - b.a.begin - first
            o["reserved"] = budget[k, offsets]
            o["slot"] = k
            tx.append(o)
            for m in o.itertuples():
                t = b.stamp(m.signal)
                require(
                    prior[k, t] == m.expert and flags[m.expert, t],
                    "策略或停用条件未生效",
                )
                a = b.stamp(m.exit) if m.exit else last
                if not m.entry:
                    a = t + 1
                else:
                    require(b.stamp(m.entry) == t + 1 and a > t + 1, "违反 T+1")
                name[k, t - first : a - first] = m.j
        history.append(h)
    require(not ((name[0] >= 0) & (name[0] == name[1])).any(), "重复股票")
    tape = (
        pd.concat(tx, ignore_index=True).sort_values(["signal", "slot"])
        if tx
        else pd.DataFrame()
    )
    cash = 1.0
    balances = np.zeros(2)
    values = np.ones((2, len(nav)))
    waiting = np.zeros(2)
    unit = np.array([h.nav.to_numpy() for h in history])
    starts, ends, active = [
        np.array([h[c].to_numpy() for h in history])
        for c in ("buys", "sells", "positions")
    ]
    actual = np.zeros_like(budget)
    for i in range(len(nav)):
        if i > 0:
            for k in range(2):
                if starts[k, i]:
                    balances[k] = waiting[k]
                    cash -= waiting[k]
                balances[k] *= unit[k, i] / unit[k, i - 1]
                if ends[k, i]:
                    cash += balances[k]
                    balances[k] = 0.0
        require(
            cash >= -1e-9
            and abs(cash - free[i]) < 1e-9
            and abs(cash + balances.sum() - nav[i]) < 1e-9,
            "复投资金不守恒",
        )
        # 另从当晚持仓和已入选名单独立推断两份预留额。忽略次日是否成交。
        wanted = []
        for k in range(2):
            r = prior[k, first + i]
            if cash <= 1e-12 or active[k, i] or r < 0 or not flags[r, first + i]:
                continue
            j = b.picks[r, first + i]
            if j < 0 or (active[1 - k, i] and name[1 - k, i] == j):
                continue
            if not wanted or wanted[0][1] != j:
                wanted.append((k, j))
        waiting[:] = 0
        if len(wanted) == 2:
            waiting[:] = [cash * weight, cash * (1 - weight)]
        if len(wanted) == 1:
            waiting[wanted[0][0]] = cash * (
                1 if active[:, i].any() else portion[first + i]
            )
        actual[:, i] = waiting
        values[:, i] = balances
    require(
        np.allclose(actual, budget, atol=1e-10, rtol=1e-10), "独立复算的预留资金有差异"
    )
    if len(tape):
        closed = tape[tape.exit.ne("")]
        require(len(closed) == n[-1] and (closed.net > 0).sum() == w[-1], "胜负校验")
    daily = pd.DataFrame(
        dict(
            day=b.dates[first:last],
            nav=nav,
            n=n,
            w=w,
            cash=free,
            position_0=values[0],
            position_1=values[1],
            budget_0=budget[0],
            budget_1=budget[1],
            buys=starts.sum(axis=0),
            sells=ends.sum(axis=0),
        )
    )
    return daily, tape


def run(early):
    tic = perf_counter()
    source = smooth.directory(early)
    out = DIR / source.name
    keys, plans, activation, days = roster(early)
    anchor = pd.read_parquet(source / "scores.parquet")
    with pb.assets(early) as b:
        require(np.array_equal(days, b.dates), "日历变化")
        label, levels = fractions(b)
        profile = pd.DataFrame(
            list(product(keys.index, range(len(levels)), SPLITS)),
            columns=["item", "scheme", "first"],
        )
        profile["algo"] = "s" + profile["item"].map(keys.id).astype(str)
        policy = (
            profile.merge(label, on="scheme", how="left")
            .rename_axis("id")
            .reset_index()
        )
        table(out / "layout.csv", policy)
        rows = profile[["item", "scheme", "first"]].to_numpy(float)
        years = range(2018, 2022) if early else range(2022, 2027)
        results = []
        orders = []
        paths = []
        checked = []
        for year in years:
            first = max(0, b.stamp(str(year) + "0101") - 1)
            last = len(days)
            scores = batch(
                plans,
                activation,
                b.picks,
                b.sold,
                b.opening,
                b.mark,
                levels,
                rows,
                first,
                last,
            )
            stats = pd.DataFrame(scores, columns=bank.DAILY)
            stats[["n", "w"]] = stats[["n", "w"]].astype(int)
            table0 = utility.annotate(pd.concat([policy, stats], axis=1))
            table0["begin"] = year
            table0["win"] = table0.w / table0.n.replace(0, np.nan)
            for index, key in enumerate(keys.id):
                source_row = anchor[(anchor.id == key) & (anchor.begin == year)].iloc[0]
                same = table0[
                    (table0["item"] == index) & (table0.on < 1) & (table0.off < 1)
                ]
                require(
                    same.n.eq(source_row.n).all() and same.w.eq(source_row.w).all(),
                    "资金比例干扰非满仓方案胜负",
                )
            results.append(table0)
            sel = table0[
                (table0.state == "常量")
                & table0.on.isin([0.5, 2 / 3, 0.75, 0.9, 1.0])
                & (table0["first"] == 0.5)
            ]
            for i in np.unique(
                [
                    *sel.index,
                    *table0.combined.nlargest(2).index,
                    *np.random.default_rng(year + 301).integers(0, len(policy), 3),
                ]
            ):
                r = policy.loc[i]
                j = r["item"]
                h, o = independent(
                    b,
                    plans[j],
                    activation[j],
                    levels[r.scheme],
                    r["first"],
                    first,
                    last,
                )
                require(
                    np.allclose(
                        rolling.stats(
                            h.nav.to_numpy(), h.n.to_numpy(), h.w.to_numpy(), 0, len(h)
                        ),
                        scores[i],
                        atol=1e-10,
                        rtol=1e-10,
                    ),
                    "两种核算不一致",
                )
                stamp = dict(id=int(i), algo=r.algo, begin=year)
                checked.append(stamp)
                paths.append(h.assign(**stamp))
                if len(o):
                    orders.append(o.assign(**stamp))
            print(
                year,
                len(policy),
                scores[:: len(levels) * len(SPLITS)].round(4).tolist(),
                round(perf_counter() - tic, 2),
                flush=True,
            )
        for path0, arr in (
            ("scores.parquet", results),
            ("orders.parquet", orders),
            ("daily.parquet", paths),
        ):
            table(out / path0, pd.concat(arr, ignore_index=True))
        table(out / "checks.csv", pd.DataFrame(checked))
        dump(
            out / "audit.json",
            dict(
                paths=len(policy) * len(years),
                checks=len(checked),
                files={
                    f.name: digest(f)
                    for f in out.iterdir()
                    if f.suffix in (".csv", ".parquet")
                },
            ),
        )


def main():
    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("--period", choices=("recent", "past", "both"), default="both")
    opt = cli.parse_args()
    for early in (False, True):
        if opt.period == ("recent" if early else "past"):
            continue
        run(early)


if __name__ == "__main__":
    main()
