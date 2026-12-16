"""两种独立入场上限、独立退出参数全交叉。归并相同成交，仅在当前市场状态内有效。"""

import argparse
from time import perf_counter
from itertools import product
import numpy as np
import pandas as pd

from . import (
    decision_set as ds,
    decision_review as dr,
    leg_engine as legs,
    pair_clock as clock,
    pair_cross as pc,
    recipes,
    reversal_cross as cross,
    tape_check as tc,
    nested,
)
from .common import init, dump, digest, table
from ..settings import require

DIR = ds.DIR / "exits"
N = 419
CAPS = len(recipes.GAPS)
PAIRS = tuple(product(range(CAPS), range(N)))
PRIMARY = {"base": 2, "formal": 5, "independent": 16}
FILES = ("exits.csv", "branches.csv", "cases.csv", "sides.csv")


def keys(pilot):
    if pilot:
        return [
            (g, s)
            for g, s in PAIRS
            if s in (0, 4, 61, 140, 171, 183, 205, 245, 385, 418)
        ]
    return list(PAIRS)


def encode(cap, sell):
    return int(cap) * N + int(sell)


def folder(case, pilot=False):
    return DIR / ("pilot" if pilot else "full") / case


def get(z, case):
    i = PRIMARY[case]
    base = case == "base"
    eligible, accepted = ds.available(z, i) if base else ds.evidence(z, i)
    original = ds.prepare(z, ds.select(z, eligible), accepted)
    refs = dr.DIR / ("base" if base else "formal")
    with np.load(nested.read(refs, z.stage + "_" + str(i) + ".npz")) as f:
        require(
            all(np.array_equal(f[c], getattr(original, c)) for c in ("p", "s", "ids")),
            "原开仓提案重建不符",
        )
    return original, accepted


def orders(z, index, accepted, labels):
    repeated = np.broadcast_to(index, (len(labels), len(index)))
    caps, sales = np.asarray(labels).T
    return tc.fills(z, repeated, accepted, caps, sales)


def metadata(z, folder, labels):
    sale = pd.read_csv(nested.read(ds.ft.DIR / z.stage, "exits.csv"))
    require(len(sale) == N, "退出网格大小不符")
    menu = pd.DataFrame(labels, columns=["cap", "sell"])
    menu["basis_points"] = np.array(recipes.GAPS)[menu.cap]
    menu["id"] = np.arange(len(menu))
    sides = z.index.copy()
    side_cols = [k for k in ["side", "cap", "sell"] if k in sides]
    sides = sides.merge(
        menu[["cap", "sell", "id"]],
        on=side_cols[1:],
        how="left",
        validate="many_to_one",
    )
    sides["id"] = sides.id.fillna(-1).astype(int)
    methods = z.method_id.loc[list(ds.DUAL)].reset_index()
    require(
        (sides.id.to_numpy()[methods[["yes", "no"]].to_numpy()] >= 0).all(),
        "需覆盖原始开盘和卖法",
    )
    methods["baseline_yes"] = sides.id.to_numpy()[methods.yes].astype(int)
    methods["baseline_no"] = sides.id.to_numpy()[methods.no].astype(int)
    for name, data in zip(FILES, (sale, menu, methods, sides), strict=True):
        path = folder / name
        if not path.exists() or z.stage == "past":
            table(path, data)
        else:
            old = pd.read_csv(path, keep_default_na=False)
            pd.testing.assert_frame_equal(old, data, check_dtype=False)


def execute(stage, case, pilot, samples):
    tic = perf_counter()
    root = folder(case, pilot)
    root.mkdir(parents=True, exist_ok=True)
    z = ds.state(stage)
    labels = keys(pilot)
    metadata(z, root, labels)
    n = len(labels)
    rng = np.random.default_rng(202612160658)
    original, accepted = get(z, case)
    report = []
    for algo, record in z.method_id.loc[list(ds.DUAL)].iterrows():
        a, b = int(record.yes), int(record.no)
        baseline = [labels.index((z.sides[j].cap, z.sides[j].sell)) for j in [a, b]]
        plans = []
        for j, k in zip((a, b), baseline, strict=True):
            p, s = orders(z, original.ids[j], accepted, labels)
            require(
                np.array_equal(p[k], original.p[j])
                and np.array_equal(s[k], original.s[j]),
                "原策略成交复核失败",
            )
            plans.append((p, s))
        mask = z.switches[int(record.state)]
        for tag, (old, years, _) in pc.SAMPLES.items():
            if old != (stage == "past") or tag not in samples:
                continue
            starts, stop = clock.aligned(z, tag)
            check = np.vstack([baseline, rng.integers(n, size=(64, 2))])
            out, ma, mb, count = legs.grid(
                *plans, mask, starts, stop, original.prices[2:], check
            )
            actual = out[:, ma[baseline[0]], mb[baseline[1]]]
            dest = root / tag / algo
            cross.write(dest, out, ma, mb, count)
            for i, year in enumerate(years):
                report.append(
                    dict(
                        algo=algo,
                        period=tag,
                        begin=year,
                        nominal=n * n,
                        tests=int(out[i].size),
                        first=len(np.unique(ma)),
                        second=len(np.unique(mb)),
                        checked=len(check),
                        **{f: actual[i][f] for f in actual.dtype.names},
                        stored=(dest / "scores.zst").stat().st_size if i == 0 else 0,
                    )
                )
            print(
                stage,
                case,
                tag,
                algo,
                n * n,
                out.shape,
                round(perf_counter() - tic, 2),
                flush=True,
            )
            del out
    summary = pd.DataFrame(report)
    for tag, part in summary.groupby("period"):
        dest = root / tag
        table(dest / "sample.csv", part)
        dump(
            dest / "audit.json",
            dict(
                checks=int(part.checked.sum()),
                nominal=int(part.nominal.sum()),
                tests=int(part.tests.sum()),
                code=digest(__file__),
                case=case,
                files={
                    "sample.csv": digest(dest / "sample.csv"),
                    **{algo: digest(dest / algo / "audit.json") for algo in ds.DUAL},
                },
            ),
        )
    print(
        case,
        len(report),
        int(summary.nominal.sum()),
        int(summary.stored.sum()),
        round(perf_counter() - tic, 2),
        flush=True,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", choices=tuple(PRIMARY))
    p.add_argument("samples", nargs="+", choices=tuple(pc.SAMPLES))
    p.add_argument("--pilot", action="store_true")
    args = p.parse_args()
    init()
    for stage in ["past", "recent"]:
        if any(pc.SAMPLES[k][0] == (stage == "past") for k in args.samples):
            execute(stage, args.case, args.pilot, args.samples)


if __name__ == "__main__":
    main()
