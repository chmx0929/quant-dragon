"""Evaluate families of nearby trading instructions rather than a single lucky parameter point."""

from __future__ import annotations

from itertools import product
from time import perf_counter

import numpy as np
import pandas as pd

from . import execution as ex, ladder, offers, shortlist
from .data import tape, DEV, read, put


def variations():
    # A fixed common radius around the preselected recipe. No row is added to the search afterwards.
    return list(product((-50, -25, 0, 25, 50), (-50, 0, 50), (-1, 0, 1), (0, 1), (0, 1)))


def perturb(orders, offers):
    moves = variations()
    n = len(orders)
    grid = np.tile(orders, (len(moves), 1))
    asks = np.tile(offers, (len(moves), 1))
    for t, (price, sell, retries, more, longer) in enumerate(moves):
        z = grid[t * n : (t + 1) * n]
        a = asks[t * n : (t + 1) * n]
        z[:, 3] += price
        z[:, 2] = np.minimum(10, z[:, 2] + more)
        z[:, 4] += longer
        active = a[:, 0] > 0
        a[active, 1] += sell
        a[active, 2] = np.maximum(1, a[active, 2] + retries)
    return grid, asks


def score(z):
    annual = z[:, :, ex.NS :: ex.NY]
    returns = annual.mean(axis=-1)
    n = z[:, :, 0]
    wins = (z[:, :, 1] - 0.5 * n) / (n + 80)
    wr = z[:, :, 1] / np.maximum(1, n)
    risk = z[:, :, 6]
    metric = returns + 1.7 * wins - 1.3 * risk + 0.25 * annual.min(axis=2) - 0.25 * annual.std(axis=2)
    score = 0.55 * np.median(metric, axis=0) + 0.45 * np.quantile(metric, 0.2, axis=0)

    def slices(prefix, array):
        return {
            prefix + str(level): np.percentile(array, level, axis=0) for level in (10, 25, 50, 75, 90)
        }

    return dict(
        neighbor_score=score,
        profitable=(returns > 0.0).mean(axis=0),
        all_positive=(annual.min(axis=2) > 0).mean(axis=0),
        **slices("return", returns),
        **slices("win", wr),
        **slices("loss", risk),
    )


def evaluate():
    tic = perf_counter()
    a = offers.proxy(tape())
    items = read(shortlist.ROOT / "policies.json")
    p, g, c, offers_list = shortlist.assemble(a, items)
    parts = []
    for i in range(0, len(c), 100):
        x, h = perturb(c[i : i + 100], offers_list[i : i + 100])
        st = ladder.run(a, p, g, x, "20200101", DEV, ex.RANGE, exits=h)
        stats = st.reshape(len(variations()), -1, st.shape[-1])
        t = pd.DataFrame(score(stats))
        t["id"] = np.arange(i, i + len(t))
        parts.append(t)
        if i % 400 == 0:
            print(i, len(x), round(perf_counter() - tic, 2), flush=True)
    frame = pd.concat(parts, ignore_index=True)
    dest = shortlist.ROOT
    frame.to_csv(dest / "neighborhood.csv", index=False, float_format="%.9g")
    info = dict(signals=len(items), variations=variations(), total=int(len(items) * len(variations())))
    put(dest / "neighborhood.json", info)
    u = pd.read_csv(dest / "shortlist.csv").merge(frame, validate="one_to_one", on="id")
    u["joint"] = u.selection * 0.5 + u.neighbor_score * 0.5
    print(
        u.sort_values("joint", ascending=False)
        .drop_duplicates(["mask", "signal", "switch"])
        .head(15)[
            "id family mask signal switch gate entry ask joint selection neighbor_score return25 loss75 win25 all_positive".split()
        ]
        .round(3)
        .to_string(index=False),
        flush=True,
    )


if __name__ == "__main__":
    evaluate()
