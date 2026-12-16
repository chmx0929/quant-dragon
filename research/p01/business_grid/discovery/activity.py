"""逐档重算成交活跃度变体及每月可见的指标。"""

from unittest.mock import patch
from time import perf_counter
import argparse
import json
import numpy as np
from . import (
    allocations,
    continuity as ct,
    continuity_variants as cv,
    menu_cases as mc,
    month_shuffle as ms,
    nominal,
    recipes,
    smooth,
)
from ..settings import require
from .common import init, digest, dump

DIR = ct.DIR / "activity"
SCALES = (
    100,
    99,
    101,
    98,
    102,
    95,
    105,
    90,
    110,
    80,
    120,
    75,
    125,
    60,
    140,
    50,
    150,
    25,
    175,
    200,
    250,
    300,
    400,
    500,
    0,
)
WINDOWS = (240, 480, 510, 720)
NAMES = tuple("选股成交额×" + str(k / 100) for k in SCALES)


def options(x):
    v = []
    for scale in SCALES:
        current = recipes.filters(x)[0].copy()
        if scale == 0:
            current = recipes.filters(x.assign(amount=np.inf))[0]
        elif scale != 100:
            current = recipes.filters(x.assign(amount=np.inf))[0]
            current[:, 1] &= x.amount.to_numpy() >= scale / 100
            current[:, 2] &= x.amount.to_numpy() >= 7 * scale / 1000
            current[:, 3] &= x.amount.to_numpy() >= scale / 100
        v.append(current)
    return np.stack(v)


def both():
    with (
        patch.object(nominal, "DIR", DIR),
        patch.object(nominal, "CASES", NAMES),
        patch.object(nominal, "options", options),
    ):
        for early in (True, False):
            nominal.catalog(early)
    yield from (True, False)


def inputs(early):
    side = "past" if early else "recent"
    path = DIR / side
    file = path / "catalog.npz"
    data = json.loads((path / "audit.json").read_bytes())
    require(
        data["labels"] == list(NAMES) and digest(file) == data["sha"], "选股候选变化"
    )
    with (
        np.load(file) as values,
        np.load(nominal.DIR / side / "catalog.npz") as original,
    ):
        result = values["picks"]
        require(
            np.array_equal(result[0], original["picks"][0])
            and np.array_equal(result[-1], original["picks"][1]),
            "成交额端点变动",
        )
    return result


def calculate(b, history, now):
    prefix = history[0][0].shape[1]
    pts = ct.slices(b.dates, "每月", prefix)
    data = smooth.stitching(history, now)
    scores = []
    for t in pts:
        end = prefix + (int(t) + 1 if t else 0)
        scores.append(np.stack([smooth.view(data, end, width) for width in WINDOWS]))
    return np.stack(scores), pts


def path_for(scale):
    return DIR / "scenarios" / str(scale)


def rebuild(early):
    started = perf_counter()
    candidates = inputs(early)
    with nominal.data(early) as b:
        stages = ms.eligibility(b.a)
        for i, scale in enumerate(SCALES):
            base = path_for(scale)
            base.mkdir(parents=True, exist_ok=True)
            folder = base / ("past" if early else "recent")
            folder.mkdir(exist_ok=True)
            target = folder / "audit.json"
            if target.exists():
                previous = json.loads(target.read_bytes())
                require(
                    previous["files"]
                    and all(
                        digest(folder / k) == v for k, v in previous["files"].items()
                    )
                    and previous["catalog"]
                    == digest(DIR / ("past" if early else "recent") / "catalog.npz"),
                    "已有文件变动",
                )
                print("checked", scale, early, flush=True)
                continue
            bundles = []
            for k, (close, opened) in enumerate(stages):
                with mc.rebuilt(b, candidates[i, k], close, opened) as cur:
                    bundles.append(allocations.series(cur))
            if early:
                np.savez_compressed(
                    folder / "history.npz",
                    **{
                        key: np.stack([x[idx] for x in bundles])
                        for idx, key in enumerate(("nav", "n", "w"))
                    },
                )
            else:
                with np.load(base / "past/history.npz") as f:
                    past = list(zip(f["nav"], f["n"], f["w"], strict=True))
                values, pts = calculate(b, past, bundles)
                np.savez_compressed(folder / "ranks.npz", scores=values, points=pts)
                with mc.rebuilt(b, candidates[i, 1], *stages[1]) as cur:
                    report = cv.capture(cur, bundles, past, folder, i, NAMES[i], None)
                    print(
                        scale,
                        report[report.algo == "c105"].equity.round(4).tolist(),
                        flush=True,
                    )
            dump(
                target,
                dict(
                    scale=scale,
                    early=early,
                    catalog=digest(
                        DIR / ("past" if early else "recent") / "catalog.npz"
                    ),
                    files={
                        k.name: digest(k)
                        for k in folder.iterdir()
                        if k.suffix in (".npz", ".csv", ".parquet")
                    },
                ),
            )
            print(
                "verified",
                early,
                i,
                scale,
                round(perf_counter() - started, 2),
                flush=True,
            )


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("task", choices=["catalog", "early", "recent"])
    opt = p.parse_args()
    if opt.task == "catalog":
        for early in both():
            inputs(early)
            print("matched", early, flush=True)
    else:
        rebuild(opt.task == "early")


if __name__ == "__main__":
    main()
