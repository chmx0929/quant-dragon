"""收盘反弹信号的价格参照，所有连续区间、参照算法和回撤深度。"""

import argparse
from itertools import product
from time import perf_counter
from types import SimpleNamespace
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    decision_cross as dc,
    decision_set as ds,
    full_tape as ft,
    tape_check as tc,
    witness_fringe as wf,
    witness_history as wh,
    witness_windows as wu,
)
from .common import init, dump, table, digest
from ..settings import require

DIR = wh.DIR / "anchors"
DEPTH = np.r_[-16.0, -14.0, np.arange(-12.0, -3.9, 0.25), -3.0, -2.0]
NAMES = (
    "majority",
    "average",
    "median",
    "trim",
    "winsor",
    "geometric",
    "triangle",
    "both",
    "no_high",
    "no_mid",
    "high",
    "low",
)
ALL = tuple((left, right) for left in range(5, 21) for right in range(left, 21))
STAGES = ("past", "recent")
TARGET = wf.CANDIDATE


def averages(data):
    # data 为昨日收盘相比各锚点价格的百分比。倒数变换后按昨日价格为 1 计算。
    m, n = data.shape
    ordered = np.sort(data, axis=1)
    full = np.isfinite(ordered).all(axis=1)
    require((np.nan_to_num(data, nan=0) > -100).all(), "非法复权比例")
    terms = 1.0 / (1.0 + data.astype(np.float64) / 100.0)
    prices = 1.0 / (1.0 + ordered.astype(np.float64) / 100.0)
    out = np.full((len(NAMES), m), np.nan, np.float32)
    out[0] = ordered[:, n // 2]
    if n == 1:
        out[:] = out[0]
        return out
    a = n // 5
    i = (n + 1) // 2
    weight = np.minimum(np.arange(n) + 1, np.arange(n, 0, -1)).astype(float)
    both = np.minimum(terms[:, :i].mean(axis=1), terms[:, -i:].mean(axis=1))
    left = terms[:, : n // 2].sum(axis=1)
    right = terms[:, -(n // 2) :].sum(axis=1)
    middle = prices[:, a : n - a]
    estimates = (
        terms.mean(axis=1),
        np.median(prices, axis=1),
        middle.mean(axis=1),
        (middle.sum(axis=1) + a * (middle[:, 0] + middle[:, -1])) / n,
        np.exp(np.log(terms).mean(axis=1)),
        (terms * weight).sum(axis=1) / weight.sum(),
        both,
        prices[:, 1:].mean(axis=1),
        (left + right) / (2 * (n // 2)),
        prices[:, 0],
        prices[:, -1],
    )
    require(len(estimates) == len(NAMES) - 1, "估计器错位")
    for k, anchor in enumerate(estimates, 1):
        val = 100 * (1.0 / anchor - 1.0)
        out[k, full] = val[full]
    return out


@njit(cache=True, parallel=True)
def assign(rows, dates, rank, signals, levels, n):
    result = np.full((len(signals), len(levels), n), -1, np.int32)
    for k in prange(len(signals)):
        best = np.full((len(levels), n), -np.inf)
        for i in range(len(rows)):
            v = signals[k, i]
            if not v < levels[-1]:
                continue
            t = dates[i]
            for j in range(len(levels) - 1, -1, -1):
                if v >= levels[j]:
                    break
                if rank[i] > best[j, t]:
                    best[j, t] = rank[i]
                    result[k, j, t] = rows[i]
    return result


def universe(z, active):
    base = z.allowed[1] & z.verdict[1] & active & z.market[33][z.daysnum]
    rows = np.flatnonzero(base).astype(np.int32)
    numbers = np.column_stack(
        [ft.width(z.stage, i).yesterday[rows] for i in range(5, 21)]
    )
    keep = np.any(numbers < DEPTH[-1], axis=1)
    return rows[keep], numbers[keep]


def build(z, rows, numbers, choose=ALL):
    chosen = []
    settings = []
    for j in range(0, len(choose), 8):
        intervals = choose[j : j + 8]
        signals = np.concatenate(
            [averages(numbers[:, lo - 5 : hi - 4]) for lo, hi in intervals]
        )
        picks = assign(
            rows, z.daysnum[rows], z.scores[1, rows], signals, DEPTH, len(z.days)
        )
        for (lo, hi), name, d in product(intervals, NAMES, DEPTH):
            settings.append((lo, hi, name, d))
        chosen.append(picks.reshape(-1, len(z.days)))
    meta = (
        pd.DataFrame(settings, columns=["low", "high", "method", "depth"])
        .rename_axis("variant")
        .reset_index()
    )
    ids = np.vstack(chosen)
    require(len(ids) == len(meta), "参照价和窗口不对齐")
    return ids, meta


def verify(z, ids, options, active, original):
    prior = ds.rb.choices(
        z,
        z.flags[1],
        z.scores[1],
        active & z.allowed[1] & z.verdict[1] & z.market[33][z.daysnum],
        z.menu,
    )
    target = z.menu[(z.menu.skip == 0) & (z.menu.need == z.menu.total // 2 + 1)].rename(
        columns={"line": "model"}
    )
    subset = options[
        (options.depth == -8)
        & ((options.method == "majority") | (options.low == options.high))
    ]
    common = subset.merge(target, on=["low", "high"])
    require(
        len(subset) == len(common)
        and np.array_equal(prior[common.model], ids[common.variant]),
        "连续窗口或退化单期参照不一致",
    )
    k = options[
        (options.low == 8)
        & (options.high == 12)
        & (options.depth == -8)
        & (options.method == "majority")
    ].variant.item()
    require(np.array_equal(ids[k], original[0]), "原五日三票拟单不符")
    return len(subset)


def options_for(z, approved, original, result):
    ids = np.vstack([original, result])
    cap = np.full(len(ids), 3, np.int32)
    cap[1] = 0
    exit_id = np.where(cap == 3, 245, 183)
    p, s = tc.fills(z, ids, approved, cap, exit_id)
    side = np.arange(1, len(ids), dtype=np.int32)
    side[0] = 0
    return SimpleNamespace(
        prices=(p, s, z.opening, z.mark),
        gates=z.switches,
        cases=pd.DataFrame(dict(yes=side, no=1, state=2, control=0)),
    )


def run(case, stage):
    now = perf_counter()
    root = DIR / case / stage
    b = wh.read(case, stage)
    z = b.z
    active, ok = (
        ds.available(z, 2) if case == "base" else ds.evidence(z, dc.PRIMARY[case])
    )
    rows, raw = universe(z, active)
    print(
        stage, "rows", len(rows), len(raw), round(perf_counter() - now, 2), flush=True
    )
    ids, menu = build(z, rows, raw)
    original, _ = wu.construct(b, active)
    valid = verify(z, ids, menu, active, original)
    root.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(root / "ids.npz", days=z.days, choices=ids)
    scores = []
    checks = 0
    for i in range(0, len(ids), 8192):
        part = options_for(z, ok, original, ids[i : i + 8192])
        data, q = wf.evaluate(z, part)
        view = data[data.variant.gt(0)].copy()
        view["variant"] += i - 1
        scores.append(view)
        checks += q
    outcome = pd.concat(scores, ignore_index=True)
    table(root / "metrics.parquet", outcome)
    table(root / "parameters.parquet", menu)
    dump(
        root / "audit.json",
        dict(
            case=case,
            stage=stage,
            source=digest(__file__),
            equal=valid,
            checks=checks,
            settings=len(ids),
            trials=len(outcome),
            files={
                k: digest(root / k)
                for k in ["parameters.parquet", "metrics.parquet", "ids.npz"]
            },
        ),
    )
    print(
        case,
        stage,
        len(ids),
        len(outcome),
        valid,
        checks,
        round(perf_counter() - now, 2),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=dc.PRIMARY)
    args = parser.parse_args()
    init()
    for stage in STAGES:
        run(args.case, stage)


if __name__ == "__main__":
    main()
