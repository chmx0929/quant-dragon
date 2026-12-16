"""投票方法的重启、缺席与按月配对抽样，含整个族的最大偏差。"""

import argparse
from contextlib import contextmanager
import json
from unittest.mock import patch
import numpy as np
import pandas as pd
from . import (
    committee as cm,
    committee_review as vr,
    continuity as ct,
    continuity_review as cr,
    continuity_uncertainty as cu,
    continuity_variants as cv,
    guarded,
    monthly_uncertainty as mu,
    omissions,
    period_bank as pb,
    regime_uncertainty as ru,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = cm.DIR / "stress"


@contextmanager
def scope(b):
    meta, order, days, perf = vr.params()
    q = meta.loc[list(vr.KEYS)].copy()
    selected = order[q.group].copy()
    selected[q["first"].to_numpy() == 1.0, 1] = -1
    q["group"] = np.arange(len(q))
    flags = np.ones((1, *b.picks.shape), bool)
    d = DIR / "recent"
    d.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(d / "schedule.npz", order=selected, enabled=flags)
    with (
        patch.object(cr, "DIR", vr.DIR),
        patch.object(ct, "DIR", DIR),
        patch.object(ct, "layout", lambda: (None, None, None, q, None)),
        patch.object(cv, "KEYS", vr.KEYS),
        patch.object(cv, "NAMES", vr.NAMES),
        patch.object(omissions, "DIR", DIR / "omissions"),
    ):
        yield meta, order, days, perf, flags


def uncertainty(b, source):
    meta, order, days, scores, flags = source
    pair = meta[["group", "gate"]].drop_duplicates().to_numpy(np.int32)
    rates = np.array(cm.WEIGHTS)
    require(
        np.array_equal(np.repeat(pair, len(rates), axis=0), meta[["group", "gate"]])
        and np.array_equal(np.tile(rates, len(pair)), meta["first"]),
        "枚举顺序变化",
    )
    args = (pair, rates, meta, list(vr.KEYS), order, flags, days, scores)
    with (
        patch.object(mu, "curves", ru.curves),
        patch.object(mu, "original", cu.reference),
    ):
        for year in (2022, 2025, 2023, 2024, 2026):
            mu.run(b, args, DIR / "uncertainty", year, 10000, 0)


def joint():
    roots = [
        guarded.DIR / "uncertainty",
        guarded.DIR / "continuity/uncertainty",
        guarded.DIR / "regime/uncertainty",
        DIR / "uncertainty",
    ]
    require(len(set(roots)) == 4, "家族来源重复")
    reports = []
    for year in range(2022, 2027):
        for block in mu.SPANS:
            arrays = []
            data = []
            count = []
            for family, root in zip("SCRV", roots, strict=True):
                d = root / str(year)
                info = json.loads((d / "audit.json").read_bytes())
                require(
                    info["seed"] == mu.SEED
                    and info["rounds"] == 10000
                    and info["full"],
                    "抽样版本错误",
                )
                sample = "samples_" + str(block) + ".npz"
                for f in [sample, "multiple.csv"]:
                    require(info["files"][f] == digest(d / f), "抽样被更新")
                frame = pd.read_csv(d / "multiple.csv")
                focus = frame[frame.months == block].assign(family=family, begin=year)
                with np.load(d / sample) as z:
                    arrays.append(
                        (z["raw"][0].copy(), z["upper"].copy(), z["lower"].copy())
                    )
                    require(len(z["raw"]) == len(focus) + 1, "候选数量不同")
                count.append(info["scheduled"])
                data.append(focus)
            require(
                count == [90720, 90720, 46800, 15120]
                and all(
                    np.allclose(x[0], arrays[0][0], equal_nan=True) for x in arrays
                ),
                "同月对照不一致",
            )
            hi = np.fmax.reduce([x[1] for x in arrays])
            lo = np.fmax.reduce([x[2] for x in arrays])
            valid = np.isfinite(hi) & np.isfinite(lo)
            z = pd.concat(data, ignore_index=True)
            z["total"] = sum(count)
            z["joint_lower"] = z.gap - np.quantile(hi[valid], 0.95)
            z["joint_upper"] = z.gap + np.quantile(lo[valid], 0.95)
            reports.append(z)
    out = DIR / "uncertainty/all_searches.csv"
    table(out, pd.concat(reports, ignore_index=True))
    dump(DIR / "uncertainty/joint.json", dict(settings=sum(count), file=digest(out)))


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("step", choices=["windows", "omissions", "uncertainty", "joint"])
    opt = p.parse_args()
    if opt.step == "joint":
        joint()
        return
    with pb.assets(False) as b, scope(b) as data:
        if opt.step == "windows":
            cr.episodes(b)
        elif opt.step == "omissions":
            omissions.analyze(b, 10000)
        else:
            uncertainty(b, data)
    if opt.step == "uncertainty":
        joint()


if __name__ == "__main__":
    main()
