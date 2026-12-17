"""Portfolio-level development checks. Start-date, operational, and regime perturbations."""

from __future__ import annotations

import argparse
from time import perf_counter

import numpy as np
import pandas as pd

from . import campaign as cp, execution as ex, ladder
from .data import OUT, DEV, tape


def choices(name, limit=2400):
    d = OUT / "campaign" / name
    a = pd.read_csv(d / "stable.csv")
    a["slices"] = 0
    b = pd.read_csv(d / "stagger.csv")
    v = pd.concat((a, b), ignore_index=True)
    return representatives(v, limit)


def representatives(v, limit):
    v = v.loc[
        (v["mask"] != "base") & (v.sent >= 64) & (v.n >= 105) & (v.dd < 0.30) & (v.ann > 0.100)
    ].copy()
    v["growth_score"] = v.robust + 0.40 * v.ann - 0.20 * v.dd
    v["spread_score"] = v.local.fillna(v.robust) * 0.55 + v.robust * 0.45
    group = ["mask", "signal", "slices"]
    rows = []
    for key in ("growth_score", "robust", "spread_score"):
        a = v.sort_values(key, ascending=False, kind="stable")
        rows.extend([a.head(limit // 5), a.drop_duplicates(group).head(limit // 5)])
    keys = "family i gate slots bid sell slices".split()
    u = pd.concat(rows).drop_duplicates(keys)
    return u.reset_index(drop=True)


def configs(r, gn):
    return np.asarray(
        [
            [
                row.i,
                gn.index(row.gate),
                row.slots,
                row.bid,
                *map(int, row.sell.split("/")),
                row.slices,
                10000,
            ]
            for row in r.itertuples()
        ],
        np.int32,
    )


def evaluate(a, p, g, orders, seed=701):
    years = range(2020, 2024)
    assert a.days[-1] <= DEV
    start = int(a.days.searchsorted("20200101"))
    regular = ladder.run(a, p, g, orders)
    result = {k: v for k, v in zip(cp.FIELDS, cp.pack(regular).T)}
    result["wr"] = regular[:, 1] / np.maximum(1, regular[:, 0])
    result["exposure"] = regular[:, 7] / (a.n - start)
    result["avg_hold"] = regular[:, 12] / np.maximum(1, regular[:, 0])
    result["fill_rate"] = regular[:, 4] / np.maximum(1, regular[:, 3])
    result["worst_year"] = regular[:, ex.NS :: ex.NY].min(axis=1)

    def store(key, st):
        result[key + "_ann"] = st[:, ex.NS :: ex.NY].mean(axis=1)
        result[key + "_dd"] = st[:, 6]
        result[key + "_wr"] = st[:, 1] / np.maximum(1, st[:, 0])

    for key, mode in [
        ("tick", ex.TICK),
        ("touch", ex.TOUCH),
        ("limit", ex.LIMIT),
        ("later", ex.DELAY),
        ("floor", ex.DEFER_FLOOR),
        ("open", ex.OPEN),
    ]:
        store(key, ladder.run(a, p, g, orders, mode=mode))
    shifted = np.stack(
        [ladder.run(a, p, g, orders, start=a.days[start + k]) for k in [1, 2, 3, 5, 10, 20, 40]]
    )
    result["late_start"] = np.quantile(shifted[:, :, ex.NS :: ex.NY].mean(axis=2), 0.2, axis=0)
    result["late_dd"] = np.quantile(shifted[:, :, 6], 0.8, axis=0)
    reset = np.stack([ladder.run(a, p, g, orders, start=f"{yr}0101", stop=f"{yr}1231") for yr in years])
    result["reset_low"] = reset[:, :, ex.NS].min(axis=0)
    result["reset_avg"] = reset[:, :, ex.NS].mean(axis=0)
    result["reset_up"] = (reset[:, :, ex.NS] > 0).sum(axis=0)
    rng = np.random.default_rng(seed)
    blackouts = []
    for _ in range(12):
        # A missed signal is determined by the date only, with no reference to the stock return.
        allow = rng.random(a.n) > 0.1
        blackouts.append(ladder.run(a, p, g & allow[None, :], orders))
    misses = np.stack(blackouts)
    result["miss_ann"] = np.quantile(misses[:, :, ex.NS :: ex.NY].mean(axis=2), 0.20, axis=0)
    result["miss_dd"] = np.quantile(misses[:, :, 6], 0.80, axis=0)
    result["miss_wr"] = np.quantile(misses[:, :, 1] / np.maximum(misses[:, :, 0], 1), 0.20, axis=0)
    return pd.DataFrame(result)


def score(r):
    rate = (r.w - 0.5 * r.n) / (r.n + 100)
    ordinary = (
        0.25 * r.ann + 0.25 * r.miss_ann + 0.2 * r.reset_avg + 0.15 * r.tick_ann + 0.15 * r.late_start
    )
    difficult = 0.40 * r.limit_ann + 0.35 * r.later_ann + 0.25 * r.touch_ann
    year_min = 0.50 * r.worst_year + 0.50 * r.reset_low
    risk = 0.40 * r.dd + 0.30 * r.miss_dd + 0.15 * r.tick_dd + 0.15 * r.later_dd
    credibility = 0.5 * rate + 0.25 * (r.miss_wr - 0.5) + 0.25 * (r.tick_wr - 0.5)
    # Block signal counts and neighbouring stability discourage isolated parameter spikes.
    evidence = np.clip(np.log((10.0 + r.sent) / 100.0), -0.5, 1.0) * 0.025
    stability = np.minimum(r.robust, 0.5)
    return (
        0.70 * ordinary
        + 0.30 * difficult
        + 0.25 * year_min
        + 1.80 * credibility
        - 1.22 * risk
        + 0.55 * stability
        + evidence
        - 1.5 * np.maximum(risk - 0.2, 0.0)
    )


def run(name):
    tic = perf_counter()
    a = tape()
    specs, p, gn, g = cp.inputs(a, name)
    c = choices(name)
    rows = configs(c, gn)
    print("start", name, len(c), flush=True)
    v = evaluate(a, p, g, rows)
    # Rebuild batch return and drawdown independently in the overlapping-lot engine.
    for field in ("ann", "dd", "n", "w"):
        assert np.allclose(v[field], c[field], atol=1.0e-6), field
    for key in v.columns:
        c[key] = v[key]
    c["review"] = score(c)
    c["gross_pct"] = 100 * np.expm1(c.ann * 4)
    c.sort_values("review", ascending=False, inplace=True, kind="stable")
    dest = OUT / "campaign" / name
    c.to_csv(dest / "review.csv", index=False, float_format="%.8g")
    print("time", round(perf_counter() - tic, 1), flush=True)
    print(
        c.drop_duplicates(["signal", "mask"])
        .head(10)[
            "mask signal gate slots bid sell slices review ann dd wr n tick_ann later_ann miss_ann miss_dd reset_low".split()
        ]
        .round(3)
        .to_string(index=False)
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="+")
    for family in parser.parse_args().names:
        run(family)
