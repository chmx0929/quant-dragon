"""成对日历块和持仓轮次。只对已经走完的账户估计区间，不把重抽当成重新交易。"""

from __future__ import annotations

import numpy as np
from numba import njit, prange
from scipy.stats import beta

from . import catalog, inputs
from . import common as c
from .inputs import DIRECT, FIRST

SEED = 88214
DRAWS = 8192
LENGTHS = (5, 10, 20, 40)


def blocks(n, w, b, draws=DRAWS):
    rng = np.random.default_rng(SEED + w + b)
    starts = rng.integers(0, n, size=(draws, (n + w - 1) // w))
    return np.ascontiguousarray(
        ((starts[:, :, None] + np.arange(w)) % n).reshape(draws, -1)[:, :n], np.int32
    )


def episodes(y):
    # 任一代表持仓的相邻区间合在一起，避免把同一轮中的两侧算成两个独立观察。
    engaged = y.max(axis=1) > 0
    prev = np.r_[False, engaged[:-1]]
    end = np.flatnonzero(~engaged & prev) + 1
    if len(end) == 0 or end[-1] != len(engaged):
        if not engaged[end[-1] if len(end) else 0 :].any() and len(end):
            end[-1] = len(engaged)
        else:
            end = np.r_[end, len(engaged)]
    return np.r_[0, end].astype(np.int32)


@njit(cache=True, parallel=True)
def calc(cuts, ids, pnl, n, w):
    z = np.empty((len(pnl), len(ids), 4))
    for job in prange(len(pnl) * len(ids)):
        j = job // len(ids)
        r = job % len(ids)
        logs = water = worst = total = ss = 0.0
        size = wins = days = 0
        for t in ids[r]:
            for i in range(cuts[t], cuts[t + 1]):
                x = pnl[j, i]
                logs += np.log1p(x)
                total += x
                ss += x * x
                water = max(water, logs)
                worst = max(worst, water - logs)
                size += n[j, i]
                wins += w[j, i]
                days += 1
        z[j, r, 0] = logs
        vol = np.sqrt(max(0.0, (ss - total * total / days) / max(1, days - 1)))
        z[j, r, 1] = (total / days) * np.sqrt(242) / vol if vol else np.nan
        z[j, r, 2] = 1.0 - np.exp(-worst)
        z[j, r, 3] = wins / size if size else np.nan
    return z


def bundle(data, b, extra=None):
    out = {**c.base(data), **catalog.read(), **(extra or {})}
    values = [c.derive(c.simulate(data, k, p, b)[1]) for k, p in out.items()]

    def get(key):
        return np.stack([g[key].to_numpy() for g in values])

    nav = get("nav")
    pnl = nav / np.column_stack([np.ones(len(nav)), nav[:, :-1]]) - 1.0
    return list(out), pnl, get("sold"), get("won"), get("held").T


def run(data, extra=None):
    inputs.check()
    src = c.strict(data)
    rows = c.collection()
    for b in (FIRST, DIRECT):
        keys, pnl, n, w, h = bundle(src, b, extra)
        m = pnl.shape[1]
        a = np.arange(m + 1, dtype=np.int32)
        real = calc(a, a[:-1][None, :], pnl, n, w)[:, 0]
        for j, k in enumerate(keys):
            size = int(n[j].sum())
            win = int(w[j].sum())
            rows["wins"].append(
                dict(
                    start=b,
                    tag=k,
                    w=win,
                    n=size,
                    win=win / size,
                    lo=beta.ppf(0.025, win, size - win + 1),
                    hi=beta.ppf(0.975, win + 1, size - win),
                )
            )
        for length in (*LENGTHS, 0):
            cuts = a if length else episodes(h)
            count = len(cuts) - 1
            ids = (
                blocks(m, length, b)
                if length
                else np.random.default_rng(SEED + b).integers(
                    0, count, (DRAWS, count), dtype=np.int32
                )
            )
            stats = calc(cuts, ids, pnl, n, w)
            for j, k in enumerate(keys):
                for trial in (
                    "v4",
                    "K15W",
                    "KK4",
                    "J",
                    "L35",
                    "L45_U",
                    "C45",
                    "M40",
                    "M45",
                ):
                    if trial == k:
                        continue
                    q = keys.index(trial)
                    calc0 = real[j] - real[q]
                    spread = stats[j] - stats[q]
                    for u, label in enumerate(("log_growth", "sharpe", "dd", "win")):
                        a1 = spread[:, u]
                        a1 = a1[np.isfinite(a1)]
                        low, median, high = np.quantile(a1, [0.025, 0.5, 0.975])
                        rows["pairs"].append(
                            dict(
                                tag=k,
                                baseline=trial,
                                start=b,
                                block=length,
                                units=count,
                                draws=len(a1),
                                metric=label,
                                observed=calc0[u],
                                low=low,
                                median=median,
                                high=high,
                                above=np.mean(a1 < 0)
                                if label == "dd"
                                else np.mean(a1 > 0),
                            )
                        )
            print("配对", b, length, flush=True)
    return c.join(rows)
