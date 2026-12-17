"""Post-selection diagnostics for the incumbent's parameter sensitivity.

No threshold or variant is written to production. The same deterministic 2,000
neighbours as in resilience.py are compared with the central parameter. Annual
portfolios start flat and mark open positions on the last day. The symmetric
partitions test ranking stability, never chronological deployability.
"""

from __future__ import annotations

import argparse
from itertools import combinations
from unittest.mock import patch

import numpy as np
import pandas as pd
from scipy.stats import rankdata

from . import baseline, order_sources, resilience, verified_orders
from .data import put


def score(x, years=1):
    """Arbitrary fixed diagnostic, with ten virtual trades at the coin-flip prior."""
    assert np.isfinite(x).all() and (x[..., 5] > 0).all()
    return (
        np.log(x[..., 5]) / years - x[..., 6] + (x[..., 1] + 5) / (x[..., 0] + 10) - 0.5
    )


def percentile(vec):
    return (rankdata(vec, method="average") - 0.5) / len(vec)


def report(x, i):
    n, w = x[i, :2]
    return dict(
        n=int(n),
        w=int(w),
        rate=float(w / n) if n else None,
        gain=float(x[i, 5] - 1),
        dd=float(x[i, 6]),
    )


def cross(annual, labels):
    """Compare disjoint sets of years. Explicitly mixes time directions."""
    results = []
    years = len(annual)
    for dev in combinations(range(years), years // 2):
        remaining = [k for k in range(years) if k not in dev]
        learn = annual[list(dev)].mean(0)
        test = annual[remaining].mean(0)
        j = int(learn.argmax())
        rank = percentile(test)
        results.append(
            dict(
                training=",".join(str(labels[k]) for k in dev),
                selected=j,
                held_out_rank=float(rank[j]),
                center_rank=float(rank[0]),
                spearman=float(np.corrcoef(percentile(learn), rank)[0, 1]),
            )
        )
    f = pd.DataFrame(results)
    return f, dict(
        count=len(f),
        median_unseen_rank=float(f.held_out_rank.median()),
        below_median=float((f.held_out_rank < 0.5).mean()),
        center_median=float(f.center_rank.median()),
        median_correlation=float(f.spearman.median()),
    )


def diagnose(a, s, settings, year1, final, output):
    labels = list(range(year1, int(final[:4]) + 1))
    rows = []
    diag = []
    for y in labels:
        begin = str(y) + "0101"
        stop = min(str(y) + "1231", final)
        active = resilience.grid(a, *settings, begin, stop)
        base = baseline.run(a, s, begin, stop)[0]
        np.testing.assert_allclose(
            active[0, [0, 1, 5, 6]],
            [base.closed.sum(), base.won.sum(), base.nav.iloc[-1], base.dd.max()],
            atol=1e-10,
        )
        annual_score = score(active)
        rank = percentile(annual_score)
        rows.append(annual_score)
        result = dict(
            year=y,
            center=report(active, 0),
            center_rank=float(rank[0]),
            neighbor_gain=float(np.median(active[1:, 5]) - 1),
            neighbor_dd=float(np.median(active[1:, 6])),
            neighbor_profitable=float(np.mean(active[1:, 5] > 1)),
        )
        if y >= year1 + 3:
            # Last ten trading days of the previous year cannot enter a ranking used in January.
            offset = int(a.days.searchsorted(begin))
            train_end = str(a.days[offset - 11])
            train = resilience.grid(a, *settings, str(year1) + "0101", train_end)
            chosen = int(score(train, (offset - 10) / 242).argmax())
            result.update(
                cutoff=train_end,
                selected=chosen,
                selected_rank=float(rank[chosen]),
                past_champion_next_year=report(active, chosen),
            )
        diag.append(result)
    annual = np.vstack(rows)
    partition, stability = cross(annual, labels)
    output.mkdir(parents=True, exist_ok=True)
    partition.to_csv(output / "partitions.csv", index=False)
    np.savez_compressed(output / "scores.npz", score=annual, year=np.array(labels))
    segments = {"all": stability}
    if year1 == 2017:
        for name, chosen in [
            ("older", slice(0, 5)),
            ("recent", slice(5, None)),
            ("official", slice(3, None)),
        ]:
            _, segments[name] = cross(annual[chosen], labels[chosen])
        prior, known = annual[:5].mean(0), annual[5:].mean(0)
        r = percentile(known)
        segments["first_to_second"] = dict(
            rank_correlation=float(np.corrcoef(percentile(prior), r)[0, 1]),
            best_rank=float(r[prior.argmax()]),
            center_before=float(percentile(prior)[0]),
            center_after=float(r[0]),
        )
    roll = [v for v in diag if "selected" in v]
    result = dict(
        neighbors=len(annual[0]) - 1,
        partitions=segments,
        annual=diag,
        rolling=dict(
            count=len(roll),
            years_above_median=int(sum(v["selected_rank"] > 0.5 for v in roll)),
            median_rank=float(np.median([v["selected_rank"] for v in roll])),
            median_fixed_rank=float(np.median([v["center_rank"] for v in roll])),
            center_beats_lagged_winner=int(
                sum(v["center_rank"] > v["selected_rank"] for v in roll)
            ),
        ),
    )
    put(output / "report.json", result)
    print(output.name, segments["all"], result["rolling"], flush=True)


def run(older=False, n=2000):
    a, s, starts, end, root = order_sources.context(older)
    first = min(starts)
    with patch.object(baseline, "START", first):
        settings = resilience.jitter(a, s, a.market, n + 1)
    for name, mode in [("with_proxy", False), ("direct_only", True)]:
        panel = verified_orders.prices(a, mode)
        diagnose(panel, s, settings, int(first[:4]), end, root / "transfer" / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--older", action="store_true")
    args = parser.parse_args()
    run(args.older)
