"""Counterfactual ranks within the identical end-of-session candidate set.

Not used for parameter selection. See CONTROL_DESIGN.md. Each session's random
choices are independent of the amount of history leading up to that session.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import components, resilience, settled, verified_orders
from .data import digest, put, read
from .draws import N, Q, SEED, select

RANKS = ("fixed", "q25", "q50", "q75", "last")
SAMPLES = ("all", "pair")


def generate(a, signal):
    p, g, c, side, count = signal
    picks = np.full((len(Q) + N * 2, a.n, 1), -1, np.int16)

    def collect(t, ordered):
        assert len(ordered) == count[t] and g[0, t] and side[t]
        picks[:, t, 0] = select(a.days[t], ordered)

    components.variants(a, signal, collect=collect)
    assert np.array_equal(picks[:1], p)
    assert np.all((picks >= 0) == (p >= 0))
    return picks, g, c


def stats(batch):
    assert np.isfinite(batch).all() and np.all(batch[:, 5] > 0)
    n, w = batch[:, :2].T
    assert np.all(n > 0)
    return dict(n=n, w=w, rate=w / n, gain=batch[:, 5] - 1, dd=batch[:, 6])


def distribution(batch, reference):
    metrics = stats(batch)
    better = np.ones(len(batch), bool)
    results = {}
    for key, values in metrics.items():
        q = np.quantile(values, [0.05, 0.5, 0.95])
        results.update(
            {
                f"{key}_{suffix}": v
                for suffix, v in zip(("p05", "median", "p95"), q, strict=True)
            }
        )
        if key in ("rate", "gain", "dd"):
            delta = (values - reference[key]) * (-1 if key == "dd" else 1)
            ahead = delta >= -1e-12
            results[key + "_at_least"] = float(ahead.mean())
            better &= ahead
    results["joint_at_least"] = float(better.mean())
    results["positive"] = float((metrics["gain"] > 0).mean())
    return results


def measure(a, settings, start, end, root, mode, count):
    picks, g, c = settings
    result = resilience.grid(a, picks, g, c, start, end)
    z = stats(result[: len(Q)])
    summary = {}
    for i, key in enumerate(RANKS):
        summary[key] = {metric: values[i] for metric, values in z.items()}
    fixed = summary["fixed"]
    path = root / mode / (start + "_" + end) / "report.json"
    if path.is_file():
        truth = read(path)["total"]
        for key, value in fixed.items():
            assert abs(truth[key] - value) < 1e-8, (mode, start, key)
    else:
        assert (start, end) in (("20170101", "20211231"), ("20220101", "20241231"))
    ok = (a.days >= start) & (a.days < end) & (picks[0, :, 0] >= 0)
    # A final-session signal cannot lead to a fill inside the requested window.
    final = np.flatnonzero(a.days <= end)[-1]
    ok[final] = False
    counts = count[ok]
    meta = dict(
        start=start,
        end=end,
        mode=mode,
        opportunities=len(counts),
        single=int((counts == 1).sum()),
        median=float(np.median(counts)),
        maximum=int(counts.max()),
    )
    ranks = [dict(**meta, rank=k, **v) for k, v in summary.items()]
    sample = []
    for i, key in enumerate(SAMPLES):
        offset = len(Q) + N * i
        values = distribution(result[offset : offset + N], fixed)
        sample.append(dict(**meta, pool=key, trials=N, **values))
    print(
        start,
        end,
        mode,
        len(counts),
        int((counts == 1).sum()),
        [round(v["gain"], 3) for v in summary.values()],
        [round(r["gain_median"], 3) for r in sample],
        flush=True,
    )
    return ranks, sample


def study(older):
    a, s, starts, end, root = settled.context(older)[:5]
    fixed, random = [], []
    tests = [(start, end) for start in starts]
    if not older:
        tests += [("20170101", "20211231"), ("20220101", "20241231")]
    settings = generate(a, s)
    for mode in ("matched", "direct_only"):
        source = verified_orders.prices(a, mode == "direct_only")
        for begin, stop in tests:
            rank, group = measure(source, settings, begin, stop, root, mode, s[4])
            fixed.extend(rank)
            random.extend(group)
    return fixed, random


def main():
    result = [study(early) for early in (True, False)]
    hashes = {}
    for key, items in zip(
        ("pool_ranks", "pool_draws"), zip(*result, strict=True), strict=True
    ):
        frame = pd.DataFrame(items[0] + items[1])
        path = settled.ROOT / (key + ".csv")
        frame.to_csv(path, index=False, float_format="%.14g", lineterminator="\n")
        hashes[path.name] = digest(path)
    put(settled.ROOT / "pool_control.json", dict(samples=N, seed=SEED, files=hashes))


if __name__ == "__main__":
    main()
