"""业务、资金和独立市场证据改变概念归属后，复算两个分支的每晚候选及成交。"""

import argparse
from time import perf_counter

import numpy as np
import pandas as pd
from . import (
    bank,
    decision_catalog as cat,
    decision_cross as dc,
    decision_labels as dl,
    decision_review as review,
    decision_set as ds,
    nested,
    pair_clock,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = cat.DIR / "study"
STAGE = "recent"


def load():
    z = cat.load(ds.state(STAGE))
    selection = (
        z.methods[z.methods.algo.str.startswith("X")].copy().reset_index(drop=True)
    )
    indexes = np.unique(selection[["yes", "no"]].to_numpy())
    z.original = indexes
    z.sides = [z.sides[i] for i in indexes]
    require(all(0 <= s.branch <= 3 for s in z.sides), "形态超出商用归属表")
    for c in ("yes", "no"):
        selection[c] = np.searchsorted(indexes, selection[c])
    z.methods = selection
    z.method_id = selection.set_index("algo")
    return z


def inputs(z, case):
    baseline = case == "base"
    task = dc.PRIMARY[case]
    eligible, accepted = ds.available(z, task) if baseline else ds.evidence(z, task)
    ref = review.DIR / ("base" if baseline else "formal")
    with np.load(nested.read(ref, "recent_" + str(task) + ".npz")) as f:
        orig = {k: f[k][z.original] for k in ("ids", "p", "s")}
        require(np.array_equal(f["day"], z.days), "归属时段错位")
    return eligible, accepted, orig


def recover(z, active, allowed, accepted):
    keep = np.zeros(len(z.points), bool)
    keep[active[active >= 0]] = True
    picks = ds.select(z, keep & allowed)
    q = ds.prepare(z, picks, accepted)
    return q


def one(z, plan, schedule, years, starts, details):
    runs = []
    tx = []
    for year, start in zip(years, starts, strict=True):
        state = review.history(z, plan, schedule, start)
        a = bank.summarize(state)
        runs.append(a.assign(algo=z.methods.algo.to_numpy(), begin=year))
        if details and year in (2022, 2025):
            found, _ = review.details(
                z,
                plan,
                schedule,
                z.methods,
                state,
                a[bank.DAILY].to_numpy(),
                year,
                start,
            )
            if len(found):
                shift = found.row.to_numpy()
                tx.append(
                    found.assign(original=z.keys[shift], replaced=z.changed[shift])
                )
    return pd.concat(runs, ignore_index=True), tx


def audits(z, plan, original):
    ids = np.where(plan.ids >= 0, z.keys[plan.ids], -1)
    require(
        np.array_equal(ids, original["ids"])
        and not z.changed[plan.ids[plan.ids >= 0]].any()
        and np.array_equal(plan.p, original["p"])
        and np.array_equal(plan.s, original["s"]),
        "扩展候选改变了原提案",
    )
    return ids.size


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", choices=tuple(dc.PRIMARY))
    p.add_argument("--limit", type=int)
    args = p.parse_args()
    init()
    clock = perf_counter()
    g = DIR / ("pilot" if args.limit else "complete") / args.case
    g.mkdir(exist_ok=True, parents=True)
    z = load()
    seq = np.load(nested.read(dl.DIR, "map.npy"), mmap_mode="r")
    query = pd.read_csv(nested.read(dl.DIR, "options.csv"))
    require(set(query.id) == set(range(len(seq))), "归属目录缺失")
    allowed, accepted, orig = inputs(z, args.case)
    table(g / "methods.csv", z.methods)
    table(g / "sides.csv", z.index.iloc[z.original].reset_index(drop=True))
    starts, stop = pair_clock.aligned(z, STAGE)
    years = pair_clock.pc.SAMPLES[STAGE][1]
    require(stop == len(z.days), "日期尾部不符")
    schedule = ds.routes(z)
    scores = []
    quota = []
    records = []
    paths = []
    for i, ids in enumerate(seq[: args.limit]):
        plan = recover(z, ids, allowed, accepted)
        if i == 0:
            tested = audits(z, plan, orig)
        q, tx = one(z, plan, schedule, years, starts, True)
        scores.append(q.assign(id=i))
        for t in tx:
            records.append(t.assign(id=i))
        quota.append(
            dict(
                id=i,
                proposals=int((plan.ids >= 0).sum()),
                changed_codes=int((plan.p != orig["p"]).sum()),
                changed_exits=int((plan.s != orig["s"]).sum()),
                replaced=int(z.changed[plan.ids[plan.ids >= 0]].sum()),
            )
        )
        paths.append(plan.ids)
        if i % 20 == 0:
            print(i, len(seq), len(tx), round(perf_counter() - clock, 2), flush=True)
    report = pd.concat(scores, ignore_index=True)
    tickets = pd.concat(records, ignore_index=True)
    ledger = review.DIR / ("base" if args.case == "base" else "formal")
    prev = pd.read_csv(nested.read(ledger, "performance.csv"))
    test = report[report.id.eq(0)].merge(
        prev[prev.scenario.eq(dc.PRIMARY[args.case])],
        on=["algo", "begin"],
        suffixes=("", "_old"),
        validate="one_to_one",
    )
    require(
        len(test) == len(years) * len(z.methods)
        and all(
            np.allclose(test[c], test[c + "_old"], rtol=1.0e-10, atol=1.0e-10)
            for c in bank.DAILY
        ),
        "基准交易不能比较",
    )
    table(g / "performance.parquet", report)
    table(g / "changes.csv", pd.DataFrame(quota))
    table(g / "orders.parquet", tickets)
    np.savez_compressed(g / "offers.npz", picks=np.stack(paths), schedule=schedule)
    dump(
        g / "audit.json",
        dict(
            code=digest(__file__),
            tests=tested,
            paths=len(report),
            trades=len(tickets),
            source=digest(cat.DIR / "audit.json"),
            assignment=digest(dl.DIR / "audit.json"),
            files={
                k: digest(g / k)
                for k in (
                    "methods.csv",
                    "sides.csv",
                    "performance.parquet",
                    "changes.csv",
                    "orders.parquet",
                    "offers.npz",
                )
            },
        ),
    )
    print(
        args.case,
        len(report),
        len(tickets),
        tested,
        round(perf_counter() - clock, 2),
        flush=True,
    )


if __name__ == "__main__":
    main()
