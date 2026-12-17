"""Record individual differences before applying the production definition to the review rerun.

No tolerance is applied around a strategy boundary. Each correction points back
to a day, a security, a known field and a verification of its previous value.
"""

from __future__ import annotations
import numpy as np
from .data import OUT, NAMES, digest, read

COLUMNS = np.array([0, 2, 4, 5, 6, 7, 8, 9, 12, 14, 15, 19, 24, 25, 28, 29, 30, 32, 33])


def differences(a, t, loc, actual):
    good = a.valid[t, loc]
    js = loc[good]
    x = a.features[t, js][:, COLUMNS]
    y = actual[good][:, COLUMNS]
    eq = (x == y) | (np.isnan(x) & np.isnan(y))
    row, col = np.where(~eq)
    return np.column_stack(
        [np.full(len(row), t), js[row], COLUMNS[col], x[row, col], y[row, col]]
    )


def store(group, a, changes):
    pairs = np.vstack(changes)
    path = OUT / ("precision_" + group + ".npz")
    np.savez_compressed(path, diff=pairs)
    if not len(pairs):
        return dict(changes=0, sha=digest(path))
    cols, counts = np.unique(pairs[:, 2].astype(int), return_counts=True)
    examples = []
    for c, n in zip(cols, counts):
        d = pairs[pairs[:, 2] == c]
        i, j, k, x, y = d[0]
        examples.append(
            dict(
                code=a.codes[int(j)],
                day=a.days[int(i)],
                field=NAMES[c],
                count=int(n),
                old=x if np.isfinite(x) else None,
                new=y if np.isfinite(y) else None,
            )
        )
    return dict(
        changes=len(pairs),
        sha=digest(path),
        beyond_tolerance=int(
            (
                ~np.isclose(
                    pairs[:, 3], pairs[:, 4], rtol=1.0e-6, atol=1.0e-5, equal_nan=True
                )
            ).sum()
        ),
        examples=examples,
    )


def corrected(a, group, report):
    file = OUT / ("precision_" + group + ".npz")
    assert digest(file) == read(OUT / (report + ".json"))["precision"]["sha"]
    with np.load(file) as z:
        changes = z["diff"]
    i, j, k = changes[:, :3].astype(int).T
    assert len(set(zip(i, j, k))) == len(i)
    assert np.array_equal(a.features[i, j, k], changes[:, 3], equal_nan=True)
    a.features[i, j, k] = changes[:, 4]
