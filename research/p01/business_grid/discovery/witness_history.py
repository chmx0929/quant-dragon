"""反弹和顺势独立证据门槛。按已保存提案重放所有目标账户并逐日手工校验。"""

import argparse
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from . import (
    bank,
    branch_evidence as be,
    decision_cross as dc,
    decision_manual as dm,
    decision_review as dr,
    decision_set as ds,
    nested,
    pair_clock,
    pair_cross,
)
from .common import init, dump, digest, table
from ..settings import require


DIR = be.DIR / "history"
NAMES = ("X0", "X3", "X54", "X57", "X63", "X66", "X117", "X120", "X473")
EVIDENCE = ((1, 0), (1, 1), (0, 0))
WATCH = tuple(f"{name}_{a}_{b}" for a, b in EVIDENCE for name in NAMES)


def destination(case):
    return DIR / "source" / case / ("base" if case == "base" else "formal")


def label(methods):
    return (
        methods.algo
        + "_"
        + methods["first"].astype(str)
        + "_"
        + methods.second.astype(str)
    )


def read(case, stage):
    root = be.DIR / case / stage
    z = be.setup(stage)
    full = pd.read_csv(nested.read(root, "methods.csv"))
    full["key"] = label(full)
    selected = full.set_index("key", drop=False).loc[list(WATCH)].reset_index(drop=True)
    targets = np.unique(selected[["yes", "no"]])
    designs = selected.copy()
    designs["source"] = designs.algo
    designs["algo"] = designs.key
    for axis in ("yes", "no"):
        designs[axis] = np.searchsorted(targets, selected[axis])
    source = pd.read_csv(nested.read(root, "sides.csv"))
    sides = source.iloc[targets].reset_index(drop=True)
    sequence = [
        ds.Side(
            *(int(v[c]) for c in ("expert", "branch", "line", "market", "cap", "sell"))
        )
        for _, v in sides.iterrows()
    ]
    with np.load(nested.read(root, "plans.npz")) as f:
        require(np.array_equal(f["days"], z.days), "股价日期不符")
        ids, op, cl = (f[k][targets] for k in ("ids", "p", "s"))
    plans = be.route(z, designs)
    active, approved = (
        ds.available(z, 2) if case == "base" else ds.evidence(z, dc.PRIMARY[case])
    )
    index = np.full_like(ids, -1)
    for group, rows in sides.groupby("layer").groups.items():
        args = [sequence[i] for i in rows]
        index[rows] = ds.select(z, active & z.verdict[group], args)
    positions = ds.prepare(z, index, approved, sequence)
    require(
        np.array_equal(ids, positions.ids)
        and np.array_equal(op, positions.p)
        and np.array_equal(cl, positions.s),
        "证据层候选与前次记录有异",
    )
    return SimpleNamespace(
        z=z, folder=root, sides=sides, methods=designs, route=plans, pos=positions
    )


def replay(case, stage):
    root = destination(case)
    b = read(case, stage)
    z = b.z
    orders = []
    curves = []
    scores = []
    starts, last = pair_clock.aligned(z, stage)
    require(last == len(z.days), "回放截止日不一致")
    for year, start in zip(pair_cross.SAMPLES[stage][1], starts, strict=True):
        hist = dr.history(z, b.pos, b.route, start)
        stats = bank.summarize(hist)
        tx, daily = dr.details(
            z,
            b.pos,
            b.route,
            b.methods,
            hist,
            stats[bank.DAILY].to_numpy(),
            year,
            start,
        )
        scores.append(
            stats.assign(algo=b.methods.algo.to_numpy(), begin=year, stage=stage)
        )
        orders.append(tx.assign(scenario=dm.CHOICES[case]))
        curves.append(daily.assign(scenario=dm.CHOICES[case]))
    metrics = pd.concat(scores, ignore_index=True)
    ledger = pd.concat(orders, ignore_index=True)
    nav = pd.concat(curves, ignore_index=True)
    comparator = pd.read_parquet(nested.read(b.folder, "summary.parquet"))
    comparator["algo"] = label(comparator)
    proof = metrics.merge(
        comparator[comparator.period.eq(stage)],
        on=["algo", "begin"],
        validate="one_to_one",
        suffixes=("", "_check"),
    )
    require(
        len(proof) == len(metrics)
        and all(
            np.allclose(proof[c], proof[c + "_check"], rtol=1.0e-10, atol=1.0e-10)
            for c in bank.DAILY
        ),
        "年度净值不符合原有证据表",
    )
    orig = pd.read_parquet(nested.read(b.folder, "orders.parquet"))
    k = ["algo", "begin", "signal", "entry", "code", "exit", "k"]
    sample = ledger[ledger.begin.eq(ledger.begin.min())]
    raw = orig[orig.algo.isin(b.methods.algo)]
    detail = sample.merge(raw, on=k, validate="one_to_one", suffixes=("", "_old"))
    require(
        len(detail) == len(raw) == len(sample)
        and np.allclose(detail.net, detail.net_old, equal_nan=True),
        "原成交名单不同",
    )
    prefix = stage + "_" + str(dm.CHOICES[case]) + ".npz"
    np.savez_compressed(
        root / prefix, ids=b.pos.ids, p=b.pos.p, s=b.pos.s, day=z.days, routes=b.route
    )
    if stage == "past":
        table(root / "sides.csv", b.sides)
        table(root / "methods.csv", b.methods)
    else:
        pd.testing.assert_frame_equal(b.sides, pd.read_csv(root / "sides.csv"))
        pd.testing.assert_frame_equal(b.methods, pd.read_csv(root / "methods.csv"))
    print(case, stage, len(metrics), len(ledger), len(nav), flush=True)
    return metrics, ledger, nav, prefix


def generate(case):
    root = destination(case)
    root.mkdir(exist_ok=True, parents=True)
    past = replay(case, "past")
    recent = replay(case, "recent")
    paths = [
        "performance.csv",
        "orders.parquet",
        "daily.parquet",
        "sides.csv",
        "methods.csv",
        past[3],
        recent[3],
    ]
    for i, name in enumerate(paths[:3]):
        table(root / name, pd.concat([past[i], recent[i]], ignore_index=True))
    dump(
        root / "audit.json",
        dict(
            recipe=digest(__file__),
            study=digest(be.__file__),
            files={name: digest(root / name) for name in paths},
        ),
    )


def manual(case, mode):
    derived = destination(case)
    with (
        patch.object(dr, "DIR", derived.parent),
        patch.object(ds, "WATCH", WATCH),
        patch.object(dm, "DIR", DIR / "audit"),
    ):
        if mode == "manual":
            dm.sequence(case)
        elif mode == "review":
            with patch.object(
                dm.roster_semantics.roster_audit, "outpath", lambda _: dm.DIR / case
            ):
                dm.roster_semantics.review(case)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case", choices=tuple(dc.PRIMARY))
    cli.add_argument("mode", choices=["generate", "manual", "review"], nargs="+")
    values = cli.parse_args()
    init()
    for mode in values.mode:
        if mode == "generate":
            generate(values.case)
        else:
            manual(values.case, mode)


if __name__ == "__main__":
    main()
