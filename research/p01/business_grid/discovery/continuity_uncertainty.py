"""对 90,720 个换序与分配参数组合重复月度配对抽样，同时检查邻近参数的稳定性。"""

import argparse
import json
from unittest.mock import patch
import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    continuity as ct,
    continuity_review as cr,
    continuity_variants as cv,
    monthly_uncertainty as mu,
    period_bank as pb,
)
from .common import init, digest
from ..settings import require

DIR = ct.DIR / "uncertainty"
BASE = mu.original


@njit(cache=True, parallel=True)
def sample(plans, cfg, order, enabled, picks, sold, opening, mark, first, stop):
    length = len(plans) * len(cfg)
    nav = np.empty((length, stop - first))
    closed = np.empty((length, stop - first), np.int16)
    wins = np.empty_like(closed)
    for k in prange(len(plans)):
        for v in range(6):
            group = plans[k, 0] + v // 3
            gate = plans[k, 1 + v % 3]
            held, n, w = ct.two(
                order[group],
                enabled[gate],
                picks,
                sold,
                opening,
                mark,
                first,
                stop,
                False,
            )
            for j in range(4 if v < 3 else 3):
                i = k * 21 + (4 * v if v < 3 else 12 + 3 * (v - 3)) + j
                weight = cfg[i % 21]
                if weight == 1.0:
                    single, total, hits = ct.two(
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
                    nav[i] = single[0]
                    closed[i] = total
                    wins[i] = hits
                else:
                    nav[i] = weight * held[0] + (1.0 - weight) * held[1]
                    closed[i] = n
                    wins[i] = w
    return nav, closed, wins


def curves(plans, cfg, order, enabled, topics, picks, sold, opening, mark, first, stop):
    return sample(plans, cfg, order, enabled, picks, sold, opening, mark, first, stop)


def parameters():
    path = ct.DIR / "recent"
    info = json.loads((path / "audit.json").read_bytes())
    for name in ("layout.csv", "schedule.npz", "scores.parquet"):
        require(digest(path / name) == info["files"][name], "换序文件变化")
    config = ct.layout()[3]
    require(config.equals(pd.read_csv(path / "layout.csv")), "方案编号变化")
    pairs = np.array([(n, *ct.GATES) for n in config.group.unique()[::2]], np.int32)
    weights = config["first"].head(21).to_numpy()
    require(
        np.array_equal(config["first"], np.tile(weights, len(pairs))), "份额顺序错位"
    )
    with np.load(path / "schedule.npz") as src:
        return (
            pairs,
            weights,
            config,
            list(cv.KEYS),
            src["order"],
            src["enabled"],
            src["days"],
            pd.read_parquet(path / "scores.parquet"),
        )


def reference(year, ids):
    calendar, raw, cut = BASE(year, [])
    history = cr.read(cr.DIR, "daily.parquet")
    dataset = [(x[0],) for x in raw]
    for key in ids:
        h = history[
            (history.algo == cv.NAMES[cv.KEYS.index(key)]) & (history.begin == year)
        ].iloc[cut:]
        require(np.array_equal(h.day, calendar.day), "数据未对齐")
        for i, name in enumerate(("nav", "n", "w")):
            dataset[i] += (h[name].to_numpy(),)
    return calendar, tuple(np.stack(s) for s in dataset), cut


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=10000)
    parser.add_argument(
        "--years", type=int, nargs="+", default=(2022, 2025, 2023, 2024, 2026)
    )
    parser.add_argument("--limit", type=int, default=0)
    opts = parser.parse_args()
    init()
    params = parameters()
    with (
        pb.assets(False) as b,
        patch.object(mu, "curves", curves),
        patch.object(mu, "original", reference),
    ):
        for y in opts.years:
            mu.run(
                b,
                params,
                DIR / "smoke" if opts.limit else DIR,
                y,
                opts.rounds,
                opts.limit,
            )


if __name__ == "__main__":
    main()
