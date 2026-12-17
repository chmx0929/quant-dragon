"""Descriptive, synchronized block resampling of the full local parameter family.

This is an after-selection diagnostic. See MULTIPLE_TESTS.md before interpreting
any numbers. No thresholds, rules, training data or orders are produced here.
"""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    baseline,
    benchmark,
    execution,
    ladder,
    resilience,
    settled,
    verified_orders,
)
from .data import put, digest
from .draws import SEED, centered_blocks

TRIALS = 4000


@njit(cache=True, parallel=True)
def all_levels(quotes, picks, gates, plans, years, ny, lo, hi, mode, exits):
    nav = np.empty((len(plans), hi - lo))
    for i in prange(len(plans)):
        stats, logs, _ = ladder._path(
            quotes,
            picks[i : i + 1],
            gates[i : i + 1],
            plans[i],
            years,
            ny,
            lo,
            hi,
            mode,
            True,
            exits,
        )
        nav[i] = logs[:, 0]
    return nav


def series(a, settings, start, end, source):
    p, g, c = settings
    assert not np.any(c[:, :, :2])
    assert len(p) == len(g) == len(c) == 2001
    period = execution.period(a, start, end)
    levels = all_levels(
        execution.quotes(a),
        p,
        g,
        c,
        *period,
        execution.RANGE,
        np.asarray(baseline.SALE, dtype=np.int32).reshape(-1),
    )
    assert np.isfinite(levels).all() and levels.min() > 0
    actual = pd.read_csv(source / "daily.csv", dtype={"day": str})
    days = a.days[period[2] : period[3]]
    assert np.array_equal(actual.day, days)
    np.testing.assert_allclose(levels[0], actual.nav, atol=1e-11, rtol=1.0e-11)
    # Reconcile the entire distribution with the independent batched grid loop.
    batch = resilience.grid(a, p, g, c, start, end)
    np.testing.assert_allclose(levels[:, -1], batch[:, 5], atol=1.0e-10, rtol=1.0e-10)
    logs = np.diff(np.log(levels), axis=1, prepend=np.zeros((len(p), 1)))
    np.testing.assert_allclose(logs[0], actual.logret, atol=1.0e-11, rtol=1.0e-11)
    return days, logs


def compare(days, changes, ref, block, start, end, mode):
    draws = centered_blocks(
        np.column_stack([changes.T, ref]), block, TRIALS, [SEED, int(start), block]
    )
    models = changes.sum(axis=1)
    best = draws[:, :-1].max(axis=1)
    assert np.all(best >= draws[:, 0])
    for name, pair, expected in [
        ("cash", np.zeros(TRIALS), 0.0),
        ("half_index", draws[:, -1], float(ref.sum())),
    ]:
        center = float(models[0] - expected)
        high = float(models.max() - expected)
        fixed = draws[:, 0] - pair
        winner = best - pair
        summary = dict(
            start=start,
            end=end,
            mode=mode,
            base=name,
            days=len(days),
            paths=len(models),
            block=block,
            replicates=TRIALS,
            log_gap=center,
            max_log_gap=high,
            fixed_hits=int((fixed >= center - 1.0e-12).sum()),
            family_hits=int((winner >= center - 1.0e-12).sum()),
            best_hits=int((winner >= high - 1.0e-12).sum()),
            null_max_median=float(np.quantile(winner, 0.50)),
            null_max_95=float(np.quantile(winner, 0.95)),
        )
        assert summary["family_hits"] >= max(
            summary["fixed_hits"], summary["best_hits"]
        )
        yield summary


def sweep(older, index):
    a, s, starts, end = settled.context(older)[:4]
    root = settled.ROOT / ("earlier" if older else "")
    with patch.object(baseline, "START", min(starts)):
        settings = resilience.jitter(a, s, a.market, 2001)
    output = []
    for mode in ("matched", "direct_only"):
        q = verified_orders.prices(a, mode == "direct_only")
        for start in starts:
            days, changes = series(
                q, settings, start, end, root / mode / (start + "_" + end)
            )
            sample = index.loc[start:end]
            assert np.array_equal(days, sample.index)
            curve = 0.5 + 0.5 * sample.close.to_numpy() / sample.pre_close.iloc[0]
            ref = np.diff(np.log(curve), prepend=0.0)
            for block in (20, 60):
                rows = list(compare(days, changes, ref, block, start, end, mode))
                output.extend(rows)
                print(
                    start,
                    mode,
                    block,
                    [(r["fixed_hits"], r["family_hits"]) for r in rows],
                    flush=True,
                )
    return output


def run():
    index, reference = benchmark.load("H00300.CSI", None)
    table = pd.DataFrame(sweep(True, index) + sweep(False, index))
    assert len(table) == 48
    path = settled.ROOT / "multiple_tests.csv"
    table.to_csv(path, index=False, float_format="%.15g", lineterminator="\n")
    put(
        settled.ROOT / "multiple_tests.json",
        dict(
            index=reference,
            samples=TRIALS,
            seed=SEED,
            sha=digest(path),
            rows=len(table),
        ),
    )


if __name__ == "__main__":
    run()
