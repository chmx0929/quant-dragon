"""Quantify loss of in-sample performance for early winners in the full development grids."""

from __future__ import annotations

import argparse
import numpy as np
from . import campaign
from .data import OUT, put


def out_of_period(name):
    info, z = campaign.load(name)
    early = []
    later = []
    # A cell is the best price / holding / exit / position count for one fixed ranking and gate.
    # Early score uses 2020-21 only. The period-specific objectives intentionally omit unavailable annual wins.
    for first in range(0, len(z), 25):
        b = z[first : first + 25]
        ret = b[..., 12:16].reshape(
            -1, len(info["slots"]) * len(info["caps"]) * len(info["exits"]), 4
        )
        dd = b[..., 16:20].reshape(ret.shape)
        n = b[..., 20:24].reshape(ret.shape)
        r = ret[:, :, :2]
        s = r.mean(axis=-1) + 0.20 * r.min(axis=-1) - dd[:, :, :2].max(axis=-1)
        s[n[:, :, :2].sum(axis=-1) < 50] = -99
        ids = np.flatnonzero(s.max(axis=1) > -90)
        j = np.argmax(s[ids], axis=1)
        x = ret[ids, j]
        y = dd[ids, j]
        raw = np.column_stack((s[ids, j], x[:, :2].mean(axis=1), y[:, :2].max(axis=1)))
        check = np.column_stack(
            (
                x[:, 2:].mean(axis=1)
                + 0.20 * x[:, 2:].min(axis=1)
                - y[:, 2:].max(axis=1),
                x[:, 2:].mean(axis=1),
                y[:, 2:].max(axis=1),
            )
        )
        early.append(raw)
        later.append(check)
    a, v = np.vstack(early), np.vstack(later)
    idx = np.argsort(-a[:, 0], kind="stable")

    def profile(k):
        ix = idx[:k]
        return dict(
            n=len(ix),
            train_median_log_year=float(np.median(a[ix, 1])),
            test_median_log_year=float(np.median(v[ix, 1])),
            test_positive=float(np.mean(v[ix, 1] > 0)),
            train_median_year_dd=float(np.median(a[ix, 2])),
            test_median_year_dd=float(np.median(v[ix, 2])),
            retained_median_or_better=float(np.mean(v[ix, 0] >= np.median(v[:, 0]))),
        )

    result = {
        key: profile(k)
        for key, k in (
            ("best", 1),
            ("top100", 100),
            ("top_1pct", len(a) // 100),
            ("all", len(a)),
        )
    }
    print(name, result["best"], result["top100"], flush=True)
    put(OUT / "campaign" / name / "split.json", result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="+")
    for n in parser.parse_args().names:
        out_of_period(n)
