"""分支方案和无分支方案采用同一批区块样本，合并三组搜参的最大偏差。"""

from unittest.mock import patch
import json
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    continuity as ct,
    continuity_uncertainty as cu,
    guarded,
    monthly_uncertainty as mu,
    period_bank as pb,
    regime as rg,
    regime_review as rr,
)
from .common import init, dump, table, digest
from ..settings import require

DIR = rg.DIR / "uncertainty"


@njit(cache=True, parallel=True)
def sample(pairs, weight, order, enabled, picks, sold, opening, mark, first, stop):
    nrows = len(pairs) * len(weight)
    wealth = np.empty((nrows, stop - first))
    n = np.empty(wealth.shape, np.int16)
    w = np.empty_like(n)
    for i in prange(len(pairs)):
        group, gate = pairs[i]
        matrix, closed, wins = ct.two(
            order[group], enabled[gate], picks, sold, opening, mark, first, stop, False
        )
        for j in range(len(weight)):
            ix = i * len(weight) + j
            if weight[j] == 1.0:
                individual, total, hits = ct.two(
                    order[group],
                    enabled[gate],
                    picks,
                    sold,
                    opening,
                    mark,
                    first,
                    stop,
                    True,
                )
                wealth[ix] = individual[0]
                n[ix] = total
                w[ix] = hits
            else:
                wealth[ix] = weight[j] * matrix[0] + (1.0 - weight[j]) * matrix[1]
                n[ix] = closed
                w[ix] = wins
    return wealth, n, w


def curves(plans, cfg, order, enabled, topics, picks, sold, opening, mark, first, stop):
    return sample(plans, cfg, order, enabled, picks, sold, opening, mark, first, stop)


def combine(year):
    parts = []
    diff = []
    sources = (guarded.DIR / "uncertainty", guarded.DIR / "continuity/uncertainty", DIR)
    require(len(set(sources)) == 3, "合并抽样时路径重复")
    for span in mu.SPANS:
        data = []
        headers = []
        for path in sources:
            root = path / str(year)
            meta = json.loads((root / "audit.json").read_bytes())
            require(
                meta["full"] and meta["rounds"] == 10000 and meta["seed"] == mu.SEED,
                "抽样需同源",
            )
            file = "samples_" + str(span) + ".npz"
            require(digest(root / file) == meta["files"][file], "抽样文件变更")
            with np.load(root / file) as f:
                data.append((f["raw"], f["upper"], f["lower"]))
            headers.append(meta["scheduled"])
            ids = pd.read_csv(root / "multiple.csv")
            sequence = ids[ids.months == span].id.tolist()
            require(
                digest(root / "multiple.csv") == meta["files"]["multiple.csv"]
                and len(sequence) + 1 == len(data[-1][0]),
                "抽样序号不符",
            )
            if len(headers) == 2:
                require(sequence[0] == 105, "对照组不是 C105")
            if len(headers) == 3:
                require(sequence == list(rr.KEYS), "切换候选序号不符")
        require(headers == [90720, 90720, 46800], "三组搜索数量不同")
        require(
            all(
                np.allclose(item[0][0], data[0][0][0], equal_nan=True) for item in data
            ),
            "配对控制不一致",
        )
        up = np.fmax.reduce([r[1] for r in data])
        down = np.fmax.reduce([r[2] for r in data])
        finite = np.isfinite(up) & np.isfinite(down)
        up = up[finite]
        down = down[finite]
        for name, path in zip(("S", "C", "R"), sources, strict=True):
            scope = pd.read_csv(path / str(year) / "multiple.csv")
            frag = scope[scope.months == span].copy()
            frag["family"] = name
            frag["tested_total"] = sum(headers)
            frag["joint_lower"] = frag.gap - np.quantile(up, 0.95)
            frag["joint_upper"] = frag.gap + np.quantile(down, 0.95)
            frag["joint_tail"] = [
                (1 + (up >= g).sum()) / (1 + len(up)) for g in frag.gap
            ]
            parts.append(frag)
        for i, k in enumerate(rr.KEYS, start=1):
            for j, metric in enumerate(mu.MEASURES[:4]):
                values = data[2][0][i, :, j] - data[1][0][1, :, j]
                values = values[np.isfinite(values)]
                sign = -1 if j == 2 else 1
                diff.append(
                    dict(
                        begin=year,
                        months=span,
                        id=k,
                        metric=metric,
                        n=len(values),
                        beats_c105=float(np.mean(values * sign > 1.0e-10)),
                        ties=float(np.mean(np.abs(values) <= 1.0e-10)),
                        low=float(np.quantile(values, 0.025)),
                        median=float(np.median(values)),
                        high=float(np.quantile(values, 0.975)),
                    )
                )
    return pd.concat(parts, ignore_index=True), pd.DataFrame(diff)


def main():
    init()
    settings, order, active, days, scores = rr.params()
    pair = settings[["group", "gate"]].drop_duplicates().to_numpy(np.int32)
    weight = np.array(rg.FRACTIONS)
    require(
        np.array_equal(
            settings[["group", "gate"]], np.repeat(pair, len(weight), axis=0)
        )
        and np.array_equal(settings["first"], np.tile(weight, len(pair))),
        "网格顺序错位",
    )
    args = (pair, weight, settings, list(rr.KEYS), order, active, days, scores)
    with (
        pb.assets(False) as b,
        rr.audit_settings(settings),
        patch.object(mu, "curves", curves),
        patch.object(mu, "original", cu.reference),
    ):
        for year in (2022, 2025, 2023, 2024, 2026):
            mu.run(b, args, DIR, year, 10000, 0)
    summarize()


def summarize():
    all_checks = []
    paired = []
    for year in range(2022, 2027):
        estimates, extra = combine(year)
        all_checks.append(estimates)
        paired.append(extra)
    table(DIR / "all_searches.csv", pd.concat(all_checks, ignore_index=True))
    table(DIR / "against_c105.csv", pd.concat(paired, ignore_index=True))
    dump(
        DIR / "audit.json",
        dict(
            files={p: digest(DIR / p) for p in ("all_searches.csv", "against_c105.csv")}
        ),
    )


if __name__ == "__main__":
    main()
