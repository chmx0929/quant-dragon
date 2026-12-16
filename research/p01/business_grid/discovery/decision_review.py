"""独立重建多组时点方案，核对每张提案和实际空仓机会。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    announced_input as ai,
    announced_replay as ar,
    bank,
    decision_set as ds,
    line_distribution as ld,
    line_train as lt,
    nested,
    pair_clock as clock,
    pair_panel as pp,
    rank_changes as rc,
    rank_train as tr,
    reversal_rank as rr,
    tape_check as tc,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = ds.DIR / "results"


def history(z, orders, plan, start):
    high = np.ones_like(plan, bool)
    return tr.simulate(plan, high, *orders.prices, start, len(z.days))


def details(z, orders, plan, methods, sim, cases, year, first):
    lots = []
    days = z.days
    high = np.ones(len(days), bool)
    for i, name in enumerate(methods.algo):
        h = rc.recheck(plan[i], high, orders.prices, first, days, z.codes, cases[i])
        for row in h:
            side = row["expert"]
            t = np.searchsorted(days, row["signal"])
            index = orders.ids[side, t]
            leg = orders.sides[side]
            require(
                index >= 0
                and row["code"] == z.codes[z.points.j.iat[index]]
                and z.daysnum[index] == t,
                "记录不在当晚第一名",
            )
            row["side"] = side
            row["expert"] = leg.expert
            row["sell"] = leg.sell
            row["row"] = index
            row["algo"] = name
            row["begin"] = year
            row["mode"] = z.book["mode"].iat[leg.expert]
            if row["entry"]:
                require(
                    t + 1 < len(days)
                    and row["entry"] == days[t + 1]
                    and (not row["exit"] or row["exit"] > row["entry"]),
                    "T+1 或实际成交错误",
                )
            lots.append(row)
    stats = pd.DataFrame(lots)
    if not len(stats):
        return pd.DataFrame(), pd.DataFrame()
    points = (
        z.points.iloc[stats.row.to_numpy()][
            [
                "t",
                "j",
                "theme",
                "wave",
                "proof",
                "verified",
                "clear",
                "agreed",
                "theme_n",
                "corr_best",
                "corr_second",
                "companions",
                "participation",
                "ratio",
                "strong",
                "weak",
            ]
        ]
        .reset_index(drop=True)
        .rename(columns={"theme": "k"})
    )
    points[["verified", "clear", "agreed"]] = points[
        ["verified", "clear", "agreed"]
    ].astype(bool)
    require(
        ((points.verified) | (points.clear)).all()
        and (points.theme_n >= 1).all()
        and (points.agreed | (stats["mode"] != "agree")).all(),
        "候选缺少归属证据",
    )
    stats = pd.concat([stats, points], axis=1)
    days = pd.DataFrame(
        dict(
            algo=np.repeat(methods.algo.to_numpy(), len(days) - first),
            begin=year,
            day=np.tile(days[first:], len(methods)),
            nav=sim[0].ravel(),
            n=sim[1].ravel(),
            w=sim[2].ravel(),
        )
    )
    return stats, days


def verify(z, choice, series, formal):
    root = ar.DIR / str(choice) / z.stage if formal else tc.DIR / z.stage
    if formal:
        with np.load(nested.read(root, "series.npz")) as f:
            p, s = f["picks"][1], f["sold"][1]
    else:
        with np.load(nested.read(root, "plans.npz")) as f:
            ids = f["entries"][choice - 1]
        p, s = tc.fills(z, ids, z.regular[choice - 1], z.book.cap, z.book.sell)
    n = 0
    for i, item in enumerate(z.sides):
        if item.branch == -1 or (
            item.branch != 1
            and item.line == 5
            and item.market == 33
            and item.sell == ds.rb.SALES[item.branch]
        ):
            require(
                np.array_equal(p[item.expert], series.p[i])
                and np.array_equal(s[item.expert], series.s[i]),
                "原单窗与重建不符 " + str(item),
            )
            n += len(z.days)
    return n


def simulate(z, scenario, formal, ledger=True):
    eligible, accepted = (
        ds.evidence(z, scenario) if formal else ds.available(z, scenario)
    )
    selected = ds.select(z, eligible)
    proposal = ds.prepare(z, selected, accepted)
    check = verify(z, scenario, proposal, formal)
    plans = ds.routes(z)
    dates, stop = clock.aligned(z, z.stage)
    years = clock.pc.SAMPLES[z.stage][1]
    outcomes = []
    events = []
    daily = []
    for start, year in zip(dates, years, strict=True):
        sim = history(z, proposal, plans, start)
        metrics = bank.summarize(sim)
        outcomes.append(
            metrics.assign(
                algo=z.methods.algo.to_numpy(), begin=year, scenario=scenario
            )
        )
        if ledger:
            rows, days = details(
                z,
                proposal,
                plans,
                z.methods,
                sim,
                metrics[bank.DAILY].to_numpy(float),
                year,
                start,
            )
            events.append(rows.assign(scenario=scenario))
            daily.append(days.assign(scenario=scenario))
    return outcomes, events, daily, proposal, check


def compare(q):
    keys = ["begin", "n", "w", "equity", "dd"]
    bases = [
        pd.read_parquet(nested.read(root, filename))
        for root, filename in [
            (pp.DIR, "metrics.parquet"),
            (rr.DIR, "performance.parquet"),
        ]
    ]
    pairs = bases[0]
    mixes = bases[1]
    control = pd.concat(
        [
            pairs[pairs.delay.eq(0)].assign(algo=lambda x: "P" + x.id.astype(str)),
            mixes[mixes["sample"] != "formation"].assign(
                algo=lambda x: "X" + x.id.astype(str)
            ),
        ],
        ignore_index=True,
    )
    raw = []
    for tag in ("past", "recent", "later"):
        grid = pd.read_parquet(nested.read(lt.DIR, tag + ".parquet"))
        query = pd.DataFrame(
            [[k, *item] for k, item in ds.LINES.items()], columns=["algo", *ld.SELECT]
        )
        reference = query.merge(grid, validate="one_to_one")
        require(len(reference) == len(ds.LINES), "窗口主对照缺失")
        raw.append(reference.assign(risk=2, begin=ld.lc.SAMPLES[tag][1]))
    control = pd.concat([control, *raw], ignore_index=True)
    n = 0
    for name in ["P", "X", "L"]:
        probe = q[q.algo.str.startswith(name)]
        if name == "L":
            probe = probe[(probe.scenario == 2) & probe.begin.isin([2018, 2022, 2025])]
        ref = control.rename(columns={"risk": "scenario"})
        pair = probe.merge(
            ref,
            on=["algo", "begin", "scenario"],
            suffixes=("", "_ref"),
            validate="one_to_one",
        )
        require(
            len(pair) == len(probe)
            and np.allclose(
                pair[keys[1:]],
                pair[[k + "_ref" for k in keys[1:]]],
                rtol=1.0e-10,
                atol=1.0e-10,
            ),
            "策略对照缺失或不符 " + name,
        )
        n += len(pair)
    return n


def main():
    init()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=["base", "formal"])
    args = parser.parse_args()
    formal = args.task == "formal"
    root = DIR / args.task
    tic = perf_counter()
    summaries = []
    trades = []
    curves = []
    tests = 0
    for stage in ("past", "recent"):
        z = ds.state(stage)
        if stage == "past":
            table(root / "methods.csv", z.methods)
            table(root / "sides.csv", z.index)
        else:
            require(
                z.methods.equals(pd.read_csv(root / "methods.csv"))
                and z.index.equals(pd.read_csv(root / "sides.csv")),
                "两期方法不一致",
            )
        names = range(len(ai.RULES)) if formal else (2, 1, 3)
        for i in names:
            ledger = i in (0, 5, 16) if formal else i == 2
            scores, events, day, offers, count = simulate(z, i, formal, ledger)
            if ledger:
                np.savez_compressed(
                    root / f"{stage}_{i}.npz",
                    p=offers.p,
                    s=offers.s,
                    ids=offers.ids,
                    day=z.days,
                    routes=ds.routes(z),
                )
            summaries.extend(scores)
            trades.extend(events)
            curves.extend(day)
            tests += count
            print(
                stage, i, count, len(events), round(perf_counter() - tic, 2), flush=True
            )
        del z
    complete = pd.concat(summaries, ignore_index=True)
    orders = pd.concat(trades, ignore_index=True)
    if formal:
        old = pd.read_csv(nested.read(DIR / "base", "performance.csv"))
        left = old[old.scenario.eq(2)].sort_values(["begin", "algo"])
        right = complete[complete.scenario.eq(0)].sort_values(["begin", "algo"])
        require(
            np.array_equal(left[["begin", "algo"]], right[["begin", "algo"]])
            and np.allclose(
                left[bank.DAILY], right[bank.DAILY], atol=1.0e-10, rtol=1.0e-10
            ),
            "公告对照不匹配",
        )
        checks = len(left)
    else:
        checks = compare(complete)
    table(root / "performance.csv", complete)
    table(root / "orders.parquet", orders)
    table(root / "daily.parquet", pd.concat(curves, ignore_index=True))
    dump(
        root / "audit.json",
        dict(
            ledger=len(orders),
            comparisons=checks,
            checks=tests,
            source=digest(__file__),
            engine=digest(ds.__file__),
            files={
                p.name: digest(p)
                for p in root.iterdir()
                if p.suffix in (".csv", ".npz", ".parquet")
            },
        ),
    )
    print(len(orders), checks, tests, round(perf_counter() - tic, 2), flush=True)


if __name__ == "__main__":
    main()
