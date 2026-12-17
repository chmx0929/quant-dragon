"""Deterministic NumPy draws shared by offline selection diagnostics and their tests."""

from __future__ import annotations

import numpy as np

N = 4096
SEED = 20261217
Q = (0, 0.25, 0.5, 0.75, 1)


def select(day, ordered, n=N):
    """The input is sorted by score descending, code ascending and contains no future quotes."""
    rng = np.random.default_rng([SEED, int(day)])
    length = len(ordered)
    index = np.floor((length - 1) * np.asarray(Q)).astype(int)
    rank = ordered[index]
    full = rng.choice(ordered, size=n)
    pair = rng.choice(ordered[:2], size=n)
    return np.concatenate((rank, full, pair))


def centered_blocks(returns, size, count, seed):
    """Each column is one path. Draw identical calendar positions for every path."""
    n, m = returns.shape
    if not 0 < size <= n or count <= 0:
        raise ValueError("invalid block or sample count")
    data = returns - returns.mean(axis=0)
    index = np.cumsum(np.vstack([np.zeros((1, m)), data, data[:size]]), axis=0)
    full = index[size : size + n] - index[:n]
    k, tail = divmod(n, size)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, n, size=(count, k + int(tail > 0)))
    out = np.zeros((count, m))
    # A batch keeps the intermediate gathers small. One common draw preserves
    # market co-movement and the shared trades of similar strategies.
    for lo in range(0, count, 64):
        s = starts[lo : lo + 64]
        group = out[lo : lo + 64]
        for j in range(k):
            group += full[s[:, j]]
        if tail:
            group += index[s[:, -1] + tail] - index[s[:, -1]]
    return out
