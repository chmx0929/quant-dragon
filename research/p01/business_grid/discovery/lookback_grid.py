"""按实际窗口长度计算两套策略的笛卡尔积。仅替换入场、重新排名同时记录。"""

from itertools import product
import argparse
import json
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    catalog_speed as fast,
    lookback_source as src,
    market_grid as mg,
    nested,
    relearn as rl,
)
from .common import init, digest, dump, table
from ..settings import require

DIR = src.DIR / "grid"
ORDER = (10, 9, 11, 8, 12, 7, 13, 6, 14, 5, 15, 16, 17, 18, 19, 20)


def load(early):
    raw = rl.raw(early)
    stage = rl.STAGES[0 if early else 1]
    with np.load(nested.read(src.DIR / stage, "series.npz")) as f:
        require(
            np.array_equal(f["days"], raw.days)
            and np.array_equal(f["widths"], src.WIDTHS),
            "窗口序列错误",
        )
        indices = f["selected"]
        grid = (f["picks"], f["sold"])
    templates = raw.book.template.to_numpy()[indices]
    require(
        np.array_equal(indices, np.flatnonzero(raw.book.template.isin(src.FOCUS))),
        "模板位置有误",
    )
    with np.load(nested.read(rl.DIR / "control", stage + ".npz")) as f:
        require(np.array_equal(f["days"], raw.days), "原路线日历有误")
        old = (f["routes"], f["high"])
    return raw, grid, indices, templates, old


def replace(data, a, b):
    original, grid, indices, templates, _ = data
    lookups = np.where(templates == 3, src.WIDTHS.index(a), src.WIDTHS.index(b))
    proposals = []
    for r, position in enumerate(original.view[3]):
        updated = []
        for value, overlay in zip(position, grid, strict=True):
            q = value.copy()
            q[indices] = overlay[lookups, r, np.arange(len(indices))]
            if a == b == 10:
                require(np.array_equal(q, value), "原方案十日窗口未复现")
            updated.append(q)
        proposals.append(tuple(updated))
    return original.replacing(proposals)


def variants():
    return sorted(
        product(ORDER, ORDER),
        key=lambda x: (
            max(abs(x[0] - 10), abs(x[1] - 10)),
            min(abs(x[0] - 10), abs(x[1] - 10)),
        ),
    )


def perform(first=None):
    clock = perf_counter()
    early = load(True)
    recent = load(False)
    all_frames = []
    for i, (a, b) in enumerate(variants()):
        if first and i >= first:
            break
        root = DIR / f"{a}_{b}"
        if (root / "audit.json").is_file():
            require(
                json.loads((root / "audit.json").read_bytes())["code"]
                == digest(__file__),
                "计算口径变化",
            )
            report = pd.read_csv(nested.read(root, "result.csv"))
        else:
            left, right = replace(early, a, b), replace(recent, a, b)
            stable = pd.concat(
                [mg.stable(left, early[-1], True), mg.stable(right, recent[-1], False)],
                ignore_index=True,
            )
            with fast.faster():
                rolling, _ = rl.replay(left, right, root / "paths", original=(i == 0))
            report = pd.concat(
                [rolling.assign(adaptive=True), stable.assign(adaptive=False)],
                ignore_index=True,
            )
            table(root / "result.csv", report)
            dump(
                root / "audit.json",
                dict(
                    code=digest(__file__),
                    files={
                        k: digest(root / k) for k in ("result.csv", "paths/audit.json")
                    },
                ),
            )
        all_frames.append(report.assign(w3=a, w6=b))
        spots = report[(report.algo == "b_r1104") & report.begin.eq(2022)]
        print(
            i + 1,
            a,
            b,
            spots.equity.round(3).to_list(),
            spots.dd.round(3).to_list(),
            round(perf_counter() - clock, 1),
            flush=True,
        )
    if first:
        return
    result = pd.concat(all_frames, ignore_index=True)
    require(
        len(result) == 16**2 * len(rl.PROFILES) * 18
        and not result.duplicated(["algo", "begin", "w3", "w6", "adaptive"]).any(),
        "交叉试验有遗漏",
    )
    table(DIR / "results.parquet", result)
    dump(
        DIR / "audit.json",
        dict(
            points=len(result),
            pairs=256,
            files={"results.parquet": digest(DIR / "results.parquet")},
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--first", type=int)
    opts = cli.parse_args()
    init()
    perform(opts.first)


if __name__ == "__main__":
    main()
