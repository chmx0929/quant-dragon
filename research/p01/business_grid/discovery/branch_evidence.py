"""让修复分支和顺势分支分别设定事前业务证据。每种方法独立选股，禁止开盘递补。"""

import argparse
from time import perf_counter

import numpy as np
import pandas as pd

from . import (
    bank,
    decision_cross as dc,
    decision_member as dm,
    decision_set as ds,
    nested,
    pair_clock as clock,
    pair_cross as pc,
    rank_train as tr,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = ds.DIR / "witness"
LABELS = (
    "原强同群",
    "本人或一位高相关财报同伴",
    "本人或两位高相关财报同伴",
    "本人或普通财报同伴",
    "本人财报",
    "本人收入占比",
    "纯强同群",
    "本人同时强同群",
    "必须有财报同伴",
    "本人或一位或强相关",
    "本人或一位或跨窗",
    "本人或一位或三者同时",
    "本人或一位或四同伴",
    "本人或两位或三者同时",
    "本人或一位且跨窗",
    "本人或一位且强价量",
)
CHECKS = (0, 72, 74, 76, 83, 85, 125, 126, 127)
BASE = (0, 0)
CANDIDATE = (1, 0)
BOTH = (1, 1)
NAMES = ("X0", "X3", "X54", "X57", "X63", "X66", "X117", "X120", "X473")


def gates(x):
    company = x.verified.eq(1)
    major = x.major.eq(1)
    support = x.agreed.eq(1)
    direct = x.sources.ge(1)
    two = x.sources.ge(2)
    strong = x.clear.eq(1)
    width = x.theme_n.ge(4)
    link = x.corr_second.ge(0.45)
    span = x.own60.ge(0.5) & x.own20.ge(0.35)
    require(
        (company | strong).all()
        and (support == x.supports.gt(0)).all()
        and (x.sources <= x.supports).all(),
        "业务与同群基础条件不符",
    )
    levels = [
        x.t.ge(0),
        company | direct,
        company | two,
        company | support,
        company,
        major,
        strong,
        company & strong,
        support,
        company | direct | link,
        company | direct | span,
        company | direct | (span & link & width),
        company | direct | width,
        company | two | (span & link & width),
        company | (direct & span),
        company | (direct & link),
    ]
    require(len(levels) == len(LABELS), "证据轴变化")
    return np.stack(levels)


def setup(stage):
    z = ds.state(stage)
    z.seq = z.methods[z.methods.algo.str.startswith("X")].copy().reset_index(drop=True)
    z.used = np.unique(z.seq[["yes", "no"]].to_numpy())
    z.limited = [z.sides[k] for k in z.used]
    require(
        all(s.branch in (0, 1) for s in np.array(z.sides)[z.seq.yes])
        and all(s.branch in (2, 3) for s in np.array(z.sides)[z.seq.no]),
        "反弹和顺势不能互换",
    )
    z.verdict = gates(z.points)
    z.inner = z.seq.copy()
    for key in ("yes", "no"):
        z.inner[key] = np.searchsorted(z.used, z.seq[key].to_numpy())
    return z


def definitions(z):
    pairs = []
    n = len(z.limited)
    for a in range(len(LABELS)):
        for b in range(len(LABELS)):
            part = z.inner.copy()
            part["yes"] += a * n
            part["no"] += b * n
            pairs.append(part.assign(first=a, second=b))
    return pd.concat(pairs, ignore_index=True)


def sides(z, case):
    risk = dc.PRIMARY[case]
    eligible, approved = (
        ds.available(z, risk) if case == "base" else ds.evidence(z, risk)
    )
    ids = [ds.select(z, eligible & gate, z.limited) for gate in z.verdict]
    spec = z.limited * len(ids)
    return ds.prepare(z, np.vstack(ids), approved, spec)


def route(z, settings, switches=None):
    gates = z.switches if switches is None else switches
    return np.where(
        gates[settings.state],
        settings.yes.to_numpy()[:, None],
        settings.no.to_numpy()[:, None],
    ).astype(np.int32)


def simulate(z, orders, design, plans, tag):
    starts, stop = clock.aligned(z, tag)
    scores = []
    batch = 512
    for first, k in zip(starts, pc.SAMPLES[tag][1], strict=True):
        q = []
        for h in range(0, len(plans), batch):
            p = plans[h : h + batch]
            out = tr.simulate(p, np.ones_like(p, bool), *orders.prices, first, stop)
            q.append(bank.summarize(out))
        metrics = pd.concat(q, ignore_index=True)
        score = pd.concat([design, metrics], axis=1)
        scores.append(score.assign(period=tag, begin=k))
    return pd.concat(scores, ignore_index=True)


def check(z, case, orders, outcomes):
    ref = dc.dr.DIR / ("base" if case == "base" else "formal")
    with np.load(
        nested.read(ref, z.stage + "_" + str(dc.PRIMARY[case]) + ".npz")
    ) as data:
        n = len(z.limited)
        require(
            np.array_equal(orders.ids[:n], data["ids"][z.used])
            and np.array_equal(orders.p[:n], data["p"][z.used])
            and np.array_equal(orders.s[:n], data["s"][z.used]),
            "原证据分支下联合提案不符",
        )
    if z.stage != "recent":
        return n * len(z.days)
    base = pd.read_parquet(
        nested.read(dm.DIR / "complete" / case, "performance.parquet")
    )
    main = outcomes[
        (outcomes.period == "recent")
        & outcomes["first"].eq(outcomes.second)
        & outcomes["first"].lt(len(CHECKS))
    ].copy()
    main["id"] = np.array(CHECKS)[main["first"]]
    cmp = main.merge(
        base,
        on=["algo", "begin", "id"],
        validate="one_to_one",
        suffixes=("", "_catalog"),
    )
    require(
        len(cmp) == len(main)
        and all(
            np.allclose(cmp[k], cmp[k + "_catalog"], rtol=1.0e-9, atol=1.0e-9)
            for k in bank.DAILY
        ),
        "展开概念与原序交叉复核未通过",
    )
    return len(cmp)


def tickets(z, orders, design, plans, stats):
    selected = np.flatnonzero(
        design.algo.isin(NAMES)
        & design["first"].isin([0, 1, 2, 9, 10, 11])
        & design.second.isin([0, 1, 2, 9, 10, 11])
    )
    starts, stop = clock.aligned(z, z.stage)
    raw = stats[
        stats.period.eq(z.stage) & stats.begin.eq(pc.SAMPLES[z.stage][1][0])
    ].reset_index(drop=True)
    info = raw.iloc[selected].copy()
    info["algo"] = (
        info.algo + "_" + info["first"].astype(str) + "_" + info.second.astype(str)
    )
    q = plans[selected]
    v = tr.simulate(q, np.ones_like(q, bool), *orders.prices, starts[0], stop)
    result, _ = dc.dr.details(
        z,
        orders,
        q,
        info,
        v,
        info[bank.DAILY].to_numpy(),
        int(info.begin.iat[0]),
        starts[0],
    )
    return result


def run(case, stage):
    tic = perf_counter()
    z = setup(stage)
    root = DIR / case / stage
    root.mkdir(exist_ok=True, parents=True)
    design = definitions(z)
    schedule = route(z, design)
    orders = sides(z, case)
    print(
        case,
        stage,
        len(design),
        len(orders.sides),
        round(perf_counter() - tic, 2),
        flush=True,
    )
    stats = pd.concat(
        [
            simulate(z, orders, design, schedule, t)
            for t in pc.SAMPLES
            if pc.SAMPLES[t][0] == (stage == "past")
        ],
        ignore_index=True,
    )
    checks = check(z, case, orders, stats)
    tx = tickets(z, orders, design, schedule, stats)
    table(root / "summary.parquet", stats)
    table(root / "rules.csv", pd.DataFrame(dict(id=range(len(LABELS)), label=LABELS)))
    table(root / "orders.parquet", tx)
    table(root / "methods.csv", design)
    table(
        root / "sides.csv",
        pd.concat(
            [z.index.iloc[z.used].assign(layer=i) for i in range(len(LABELS))],
            ignore_index=True,
        ),
    )
    np.savez_compressed(
        root / "plans.npz", ids=orders.ids, p=orders.p, s=orders.s, days=z.days
    )
    dump(
        root / "audit.json",
        dict(
            method=digest(__file__),
            checks=checks,
            total=len(stats),
            stage=stage,
            case=case,
            files={
                k: digest(root / k)
                for k in (
                    "plans.npz",
                    "orders.parquet",
                    "summary.parquet",
                    "rules.csv",
                    "methods.csv",
                    "sides.csv",
                )
            },
        ),
    )
    print(
        case,
        stage,
        len(stats),
        len(tx),
        checks,
        round(perf_counter() - tic, 2),
        flush=True,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", choices=tuple(dc.PRIMARY))
    p.add_argument("stages", nargs="+", choices=("past", "recent"))
    args = p.parse_args()
    init()
    for tag in args.stages:
        run(args.case, tag)


if __name__ == "__main__":
    main()
