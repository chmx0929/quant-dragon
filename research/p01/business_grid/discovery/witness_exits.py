"""只改变卖点。逐笔控制持有期，与真实单仓经过的持仓机会分开记录。"""

from dataclasses import replace
import argparse
from time import perf_counter

import numpy as np
import pandas as pd

from . import (
    bank,
    decision_cross as dc,
    decision_review as dr,
    decision_set as ds,
    pair_clock,
    pair_cross as pc,
    rank_train as tr,
    witness_history as wh,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = wh.DIR / "exits"
DEFAULT = (245, 183)
CORE = ((245, 183), (3, 183), (245, 6), (3, 6), (246, 183), (3, 207), (245, 207))
ALTS = (245, 183, 246, 3, 4, 5, 6, 7, 8, 159, 181, 207)


def amounts(b):
    pool = list(
        dict.fromkeys(
            [*CORE, *[(e, 183) for e in range(419)], *[(245, e) for e in range(419)]]
        )
    )
    index = {}
    layers = []
    book = []
    pick = []
    for i, r in b.methods.iterrows():
        yes, no = int(r.yes), int(r.no)
        require(
            (b.sides.sell.iat[yes], b.sides.sell.iat[no]) == DEFAULT, "默认卖点改变"
        )
        for e1, e2 in pool:
            tags = []
            for key in ((yes, e1), (no, e2)):
                if key not in index:
                    j, s = key
                    index[key] = len(layers)
                    layers.append(replace(b.pos.sides[j], sell=s))
                    pick.append(j)
                tags.append(index[key])
            book.append(
                dict(
                    algo=r.algo,
                    state=int(r.state),
                    yes=tags[0],
                    no=tags[1],
                    positive=e1,
                    negative=e2,
                    core=(e1, e2) in CORE,
                )
            )
    return pd.DataFrame(book), layers, pick


def hypothetical(z, orders):
    h = orders[orders.entry.ne("")].copy()
    rows = h.row.to_numpy()
    code = z.points.j.to_numpy()[rows]
    t = z.daysnum[rows]
    events = z.event[rows]
    price = z.opening[t + 1, code]
    require((events >= 0).all() and (price > 0).all(), "替代退出缺少真实入场")
    dates = np.append(z.days, "")
    for k in ALTS:
        when = z.sales[events, k]
        closed = when < len(z.days)
        value = np.where(
            closed, z.opening[when.clip(max=len(z.days) - 1), code], z.mark[-1, code]
        )
        h["d" + str(k)] = dates[when]
        h["r" + str(k)] = value / price - 1
        match = h.sell.eq(k)
        ended = match & h.exit.ne("")
        require(
            np.array_equal(dates[when[match]], h.exit[match])
            and np.allclose(
                h.net[ended], (value / price - 1)[ended], rtol=1.0e-10, atol=1.0e-10
            ),
            "同一交易原卖点不能复现",
        )
    return h


def run(case, stage):
    tic = perf_counter()
    dest = DIR / case / stage
    b = wh.read(case, stage)
    z = b.z
    df, layers, pick = amounts(b)
    _, accepted = (
        ds.available(z, 2) if case == "base" else ds.evidence(z, dc.PRIMARY[case])
    )
    orders = ds.prepare(z, b.pos.ids[pick], accepted, layers)
    core = np.flatnonzero(df.core.to_numpy())
    path = wh.be.route(z, df.iloc[core])
    scores = []
    ledger = []
    for tag, (old, years, _) in pc.SAMPLES.items():
        if (stage == "past") != old:
            continue
        starts, stop = pair_clock.aligned(z, tag)
        for year, start in zip(years, starts, strict=True):
            frames = []
            for i in range(0, len(df), 512):
                route = wh.be.route(z, df.iloc[i : i + 512])
                q = tr.simulate(
                    route, np.ones_like(route, bool), *orders.prices, start, stop
                )
                frames.append(bank.summarize(q))
            m = pd.concat(frames, ignore_index=True)
            scores.append(pd.concat([df, m], axis=1).assign(period=tag, begin=year))
            if tag == stage:
                choose = df.iloc[core].copy()
                choose["algo"] = np.arange(len(core)).astype(str)
                raw = dr.history(z, orders, path, start)
                tx, _ = dr.details(
                    z,
                    orders,
                    path,
                    choose,
                    raw,
                    m[bank.DAILY].iloc[core].to_numpy(),
                    year,
                    start,
                )
                actual = df.iloc[core[tx.algo.to_numpy(int)]].reset_index(drop=True)
                tx["algo"] = actual.algo
                tx[["positive", "negative"]] = actual[
                    ["positive", "negative"]
                ].to_numpy()
                ledger.append(tx)
    all_orders = pd.concat(ledger, ignore_index=True)
    ref = all_orders[(all_orders.positive == 245) & (all_orders.negative == 183)]
    alt = hypothetical(z, ref)
    outcomes = pd.concat(scores, ignore_index=True)
    history = wh.destination(case)
    source = pd.read_csv(wh.nested.read(history, "performance.csv"))
    test = outcomes[
        (outcomes.period == stage)
        & (outcomes.positive == 245)
        & (outcomes.negative == 183)
    ]
    v = test.merge(
        source, on=["algo", "begin"], suffixes=("", "_ref"), validate="one_to_one"
    )
    require(
        len(test) == len(v)
        and all(
            np.allclose(v[k], v[k + "_ref"], rtol=1.0e-10, atol=1.0e-10)
            for k in bank.DAILY
        ),
        "原卖法的账户不一致",
    )
    for key, data in [
        ("outcomes", outcomes),
        ("hypothetical", alt),
        ("tickets", all_orders),
    ]:
        table(dest / (key + ".parquet"), data)
    dump(
        dest / "audit.json",
        dict(
            engine=digest(__file__),
            case=case,
            paths=len(outcomes),
            controlled=len(alt),
            orders=len(all_orders),
            checks=len(v),
            files={p.name: digest(p) for p in dest.glob("*.parquet")},
        ),
    )
    print(
        case,
        stage,
        len(outcomes),
        len(alt),
        len(all_orders),
        round(perf_counter() - tic, 2),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case", choices=tuple(dc.PRIMARY))
    args = cli.parse_args()
    init()
    for stage in ("past", "recent"):
        run(args.case, stage)


if __name__ == "__main__":
    main()
