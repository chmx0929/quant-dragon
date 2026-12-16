"""分阶段入选的参照方法，独立核对收盘第一名、T+1、次日拒单与持仓净值。"""

import argparse
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
import pandas as pd
from . import (
    bank,
    anchor_train as at,
    decision_review as dr,
    decision_set as ds,
    decision_cross as dc,
    nested,
    pair_clock,
    pair_cross,
    witness_anchors as wa,
    witness_history as wh,
)
from .common import init, digest, dump, table
from ..settings import require

DIR = wa.DIR / "accounts"
TARGET = 21337
REFERENCE = 21774
DOCKET = (
    1363,
    1364,
    3144,
    3317,
    2907,
    8906,
    21330,
    21336,
    21337,
    21338,
    21774,
    21780,
    21781,
    21782,
    21811,
    21996,
)
WATCH = tuple("A" + str(v) for v in DOCKET)


def destination(case):
    return DIR / "source" / case / ("base" if case == "base" else "formal")


def variants(case):
    result = set(DOCKET)
    for k in {case, "base"}:
        f = pd.read_csv(nested.read(at.DIR / k, "ranking.csv"))
        result |= set(f.variant)
    return sorted(result)


def setup(case, stage, targets):
    b = wh.read(case, stage)
    z = b.z
    folder = wa.DIR / case / stage
    active, ok = (
        ds.available(z, 2) if case == "base" else ds.evidence(z, dc.PRIMARY[case])
    )
    definitions = (
        pd.read_parquet(nested.read(folder, "parameters.parquet"))
        .iloc[targets]
        .copy()
        .reset_index(drop=True)
    )
    require(np.array_equal(definitions.variant, targets), "候选编号不符")
    with np.load(nested.read(folder, "ids.npz")) as data:
        require(np.array_equal(z.days, data["days"]), "信号日不符")
        selected = data["choices"][targets]
    # 把参照价重建后的候选与原来逐日选股、证据和量价条件交叉核验。
    x = z.points
    same = definitions.index[definitions.variant == REFERENCE][0]
    spec = b.methods.set_index("algo").loc[wa.TARGET]
    require(np.array_equal(selected[same], b.pos.ids[spec.yes]), "五日多数票账户不符")
    other = b.pos.ids[spec.no]
    order = np.vstack([selected, other])
    sides = [b.pos.sides[spec.yes]] * len(selected) + [b.pos.sides[spec.no]]
    codes = [vars(v) for v in sides]
    legs = pd.DataFrame(codes)
    legs["layer"] = np.r_[np.ones(len(selected), int), 0]
    legs["variant"] = np.r_[targets, -1]
    # line 在原菜单中只代表一个具体窗口。非原样反弹方法用独立编号标识。
    legs.loc[legs.variant.ge(0), "line"] = -1
    methods = pd.DataFrame(
        dict(
            algo=["A" + str(v) for v in targets],
            state=2,
            yes=np.arange(len(targets)),
            no=len(targets),
        )
    )
    approvals = ds.prepare(z, order, ok, sides)
    require(np.array_equal(order, approvals.ids), "参照方法在未开启日期下单")
    seen = np.unique(selected[selected >= 0])
    require(
        np.all((active & z.allowed[1] & z.verdict[1])[seen])
        and (x.agreed.iloc[seen] == 1).all(),
        "反弹计划越过硬性门槛",
    )
    matrices = np.where(
        z.switches[2][None, :], np.arange(len(targets))[:, None], len(targets)
    ).astype(np.int32)
    return SimpleNamespace(
        z=z,
        methods=methods,
        sides=legs,
        pos=approvals,
        route=matrices,
        definitions=definitions,
        folder=folder,
    )


def replay(case, stage, targets, root):
    b = setup(case, stage, targets)
    z = b.z
    ledgers = []
    daily = []
    result = []
    starts, end = pair_clock.aligned(z, stage)
    require(end == len(z.days), "分段截止不符")
    for year, start in zip(pair_cross.SAMPLES[stage][1], starts, strict=True):
        q = dr.history(z, b.pos, b.route, start)
        scores = bank.summarize(q)
        tx, h = dr.details(
            z, b.pos, b.route, b.methods, q, scores[bank.DAILY].to_numpy(), year, start
        )
        result.append(
            scores.assign(algo=b.methods.algo, variant=targets, stage=stage, begin=year)
        )
        daily.append(h.assign(scenario=dc.PRIMARY[case]))
        ledgers.append(tx.assign(scenario=dc.PRIMARY[case]))
    stats = pd.concat(result, ignore_index=True)
    ref = pd.read_parquet(
        nested.read(b.folder, "metrics.parquet"), filters=[("period", "==", stage)]
    )
    compare = stats.merge(
        ref, on=["variant", "begin"], suffixes=("", "_ref"), validate="one_to_one"
    )
    require(
        len(stats) == len(compare)
        and all(
            np.allclose(compare[k], compare[k + "_ref"], rtol=1.0e-10, atol=1.0e-10)
            for k in bank.DAILY
        ),
        "年度收益回核出错",
    )
    prefix = stage + "_" + str(dc.PRIMARY[case]) + ".npz"
    np.savez_compressed(
        root / prefix, ids=b.pos.ids, p=b.pos.p, s=b.pos.s, day=z.days, routes=b.route
    )
    for key, info in (
        ("methods.csv", b.methods),
        ("sides.csv", b.sides),
        ("anchors.csv", b.definitions),
    ):
        if stage == "past":
            table(root / key, info)
        else:
            pd.testing.assert_frame_equal(info, pd.read_csv(root / key))
    tx = pd.concat(ledgers, ignore_index=True)
    h = pd.concat(daily, ignore_index=True)
    print(case, stage, len(stats), len(tx), len(h), flush=True)
    return stats, tx, h, prefix


def generate(case):
    choices = variants(case)
    root = destination(case)
    root.mkdir(parents=True, exist_ok=True)
    blocks = [replay(case, stage, choices, root) for stage in wa.STAGES]
    files = [
        "performance.csv",
        "orders.parquet",
        "daily.parquet",
        "methods.csv",
        "sides.csv",
        "anchors.csv",
        *(b[-1] for b in blocks),
    ]
    for i, name in enumerate(files[:3]):
        table(root / name, pd.concat([b[i] for b in blocks], ignore_index=True))
    dump(
        root / "audit.json",
        dict(
            engine=digest(__file__),
            selection=digest(at.DIR / case / "audit.json"),
            total=len(choices),
            files={name: digest(root / name) for name in files},
        ),
    )


def manual(case, mode):
    with (
        patch.object(wh, "destination", destination),
        patch.object(wh, "WATCH", WATCH),
        patch.object(wh, "DIR", DIR),
    ):
        wh.manual(case, mode)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=dc.PRIMARY)
    parser.add_argument("methods", nargs="+", choices=["generate", "manual", "review"])
    args = parser.parse_args()
    init()
    for item in args.methods:
        if item == "generate":
            generate(args.case)
        else:
            manual(args.case, item)


if __name__ == "__main__":
    main()
