"""Paired, post-selection component checks. Never supplies production parameters."""

from __future__ import annotations

import argparse
import numpy as np
import pandas as pd

from . import baseline, evidence, settled, verified_orders
from .data import put

KEYS = ("fixed", "no_peer_gate", "no_peer_score", "no_peers", "second", "no_market")


def variants(a, signal, *, collect=None):
    p, g, c, side, _ = signal
    result = {key: np.full_like(p, -1) for key in KEYS}
    for t in np.flatnonzero(side):
        f = a.features[t].astype(np.float64, copy=False)
        r, r5, body, loc, amt, px, flow, ma, brk, prev = f[
            :, [0, 2, 5, 6, 7, 8, 9, 12, 15, 19]
        ].T
        strength, g1, g3, g5, g20, width = f[:, [25, 28, 29, 30, 32, 33]].T
        group = (g1 > 0) & (width >= 0.5)
        base = (
            a.eligible[t]
            & (px > 2)
            & (r < 9.8)
            & (r > -9.8)
            & (loc > 0.65)
            & np.isfinite(f[:, [2, 4, 5, 9]]).all(axis=1)
        )
        if side[t] == 2903:
            group &= (strength >= 0.5) & (g3 > 0)
            base &= (amt >= 0.7) & (prev < 12) & (r > 3) & (body > 1) & (ma > 0)
            direct = 2 * loc + np.minimum(4, flow) + 0.35 * body
            score = direct + 2 * strength + width + 0.2 * g1
        else:
            assert side[t] == 1277
            base &= (
                (amt >= 2)
                & (px >= 3)
                & (prev < 10)
                & (r > 3.5)
                & (flow > 1.1)
                & (brk > 0)
                & (ma > 1)
            )
            direct = -r5 + 0.75 * r + loc
            score = direct + np.nan_to_num(g5) + 0.2 * np.nan_to_num(g20)

        def rank(pool, values, n=0):
            choices = np.flatnonzero(pool & np.isfinite(values))
            if len(choices) <= n:
                return -1
            return int(choices[np.argsort(-values[choices], kind="stable")[n]])

        j = rank(base & group, score)
        result["no_market"][0, t, 0] = j
        if not g[0, t]:
            continue
        assert (
            j == p[0, t, 0]
            and int((base & group & np.isfinite(score)).sum()) == signal[4][t]
        )
        if collect is not None and j >= 0:
            candidates = np.flatnonzero(base & group & np.isfinite(score))
            ordered = candidates[np.argsort(-score[candidates], kind="stable")]
            assert ordered[0] == j
            collect(t, ordered)
        result["fixed"][0, t, 0] = j
        result["second"][0, t, 0] = rank(base & group, score, 1)
        # A missing relation cannot create a favourable score. When the gate
        # is removed we retain technical scores and zero-fill only missing terms.
        candidate = score
        if side[t] == 2903:
            candidate = (
                direct
                + 2 * np.nan_to_num(strength)
                + np.nan_to_num(width)
                + 0.2 * np.nan_to_num(g1)
            )
        result["no_peer_gate"][0, t, 0] = rank(base, candidate)
        result["no_peer_score"][0, t, 0] = rank(base & group, direct)
        result["no_peers"][0, t, 0] = rank(base, direct)
    assert np.array_equal(result["fixed"], p)
    return {
        k: (v, g if k != "no_market" else (side > 0)[None], c)
        for k, v in result.items()
    }


def paired(changes, block, n=4000):
    """Sum paired daily log-return differences over full circular blocks and a final remainder."""
    size = len(changes)
    generator = np.random.default_rng(20261217 + block)
    z = np.cumsum(
        np.vstack([np.zeros(changes.shape[1]), changes, changes[:block]]), axis=0
    )
    k, tail = divmod(size, block)
    sim = np.zeros((n, changes.shape[1]))
    for run in range(k + int(tail > 0)):
        i = generator.integers(0, size, size=n)
        j = i + (block if run < k else tail)
        sim += z[j] - z[i]
    values = np.quantile(sim, [0.05, 0.50, 0.95], axis=0)
    return [
        dict(
            p05=float(x), median=float(y), p95=float(z), positive=float((v > 0).mean())
        )
        for (x, y, z), v in zip(values.T, sim.T)
    ]


def run(older):
    a, s, starts, end, root, _, _ = settled.context(older)
    options = variants(a, s)
    target = root / "components"
    target.mkdir(exist_ok=True, parents=True)
    results = []
    for mode, q in [("matched", a), ("direct_only", verified_orders.prices(a, True))]:
        for start in starts:
            summary = {}
            histories = {}
            for key, setting in options.items():
                df, _ = baseline.run(q, setting, start, end)
                summary[key] = evidence.summary(df)
                histories[key] = df.logret.to_numpy()
            base = histories["fixed"]
            annualized = 242.0 / len(base)
            keys = KEYS[1:]
            changes = np.stack([base - histories[k] for k in keys], axis=1)
            comparisons = {}
            for block in (20, 60):
                checks = paired(changes, block)
                comparisons[str(block)] = {
                    k: dict(v, annual_log_gap=float(vec.sum() * annualized))
                    for k, v, vec in zip(keys, checks, changes.T)
                }
            results.append(
                dict(
                    study=mode,
                    start=start,
                    end=end,
                    summary=summary,
                    paired_log_ratio=comparisons,
                )
            )
            print(
                mode, start, {k: round(summary[k]["gain"], 3) for k in KEYS}, flush=True
            )
    put(target / "report.json", results)
    pd.DataFrame(
        [
            dict(study=x["study"], start=x["start"], key=k, **m)
            for x in results
            for k, m in x["summary"].items()
        ]
    ).to_csv(target / "results.csv", index=False)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--older", action="store_true")
    run(p.parse_args().older)
