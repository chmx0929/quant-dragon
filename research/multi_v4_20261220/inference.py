"""选择偏差诊断。相同季度对全体候选共同换号，保持同一市场冲击及策略间相关性。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from research.d2w_v4_20261220.multiple import maxima, signs

from . import joint, priority, tilts
from .engine import sim, walk
from .rules import REF, space
from .universe import G


@njit(cache=True, parallel=True)
def blocks(t, b, lo):
    x = np.empty((len(b), 15))
    y = np.empty_like(x)
    shock = np.empty((0, 2), np.int32)
    n = len(t.day) - lo
    for i in prange(len(b)):
        ix = np.empty(1, np.int32)
        ix[0] = i
        v, r = walk(t, b, ix, lo, len(t.day), 0, shock, 2)
        last = 1.0
        for j in range(15):
            x[i, j] = r[j, 0] * 242.0 / (n * max(v[5], 1.0e-12))
            y[i, j] = np.log(r[j, 1] / last)
            last = r[j, 1]
    return x, y


def vectors(d):
    g = d.nav / d.nav.shift(fill_value=1)
    q = g.index // 10000 * 4 + (g.index // 100 % 100 - 1) // 3
    p = g - 1.0
    sharpe = (
        (p * np.sqrt(242.0) / (len(p) * p.std(ddof=1))).groupby(q).sum()
    ).to_numpy()
    growth = np.log(g).groupby(q).sum().to_numpy()
    assert len(sharpe) == 15
    return sharpe, growth


def exercise(a, f, q, anchors, dual=None):
    t = a.tape
    lo = t.day.searchsorted(G)
    periods = t.day[lo:] // 10000 * 4 + (t.day[lo:] // 100 % 100 - 1) // 3
    assert len(np.unique(periods)) == 15
    # 仅使用报告内明确列出的基准和策略全集，历史上已淘汰的假设并不在内。
    tests = [space(), priority.mainset()[0], joint.create(f)[2]]
    tilt = np.array(
        [
            tilts.apply(v, k, f)
            for v in anchors.values()
            for k in range(len(tilts.series(f)))
        ],
        float,
    )
    tests += [tilt, np.array([r for r in q.values() if not isinstance(r, dict)], float)]
    xt = []
    yt = []
    sig = signs(15)
    for b in tests:
        x, y = blocks(t, b, lo)
        for i in [0, len(b) // 2, len(b) - 1]:
            d, v = sim(t, priority.view(b[i]))
            np.testing.assert_allclose(vectors(d), [x[i], y[i]], atol=1.0e-10)
        xt.append(x)
        yt.append(y)
    pair = dual or {}
    if pair:
        extra = [vectors(d) for d in pair.values()]
        xt.append(np.array([z[0] for z in extra]))
        yt.append(np.array([z[1] for z in extra]))
    vectors_by = {k: vectors(sim(t, r)[0]) for k, r in q.items()}
    vectors_by.update({k: vectors(d) for k, d in pair.items()})
    rows = []
    samples = []
    envelope = {}
    for name, table, v in [("sharpe", xt, 0), ("growth", yt, 1)]:
        x = np.vstack(table)
        assert np.isfinite(x).all()
        for base in ("D2", "W"):
            ref = vectors(sim(t, REF[base])[0])[v]
            dest = maxima(x, ref, False)
            envelope[name + "_" + base] = dest
            # 随机切片与全枚举做独立比对。
            rng = np.random.default_rng(2026122101)
            y = x[rng.integers(len(x), size=91)] - ref
            trial = (sig @ y.T).max(axis=1)
            np.testing.assert_allclose(trial, maxima(y + ref, ref, False), atol=1e-10)
            assert np.all(dest >= trial - 1e-10)
            for k, vec in vectors_by.items():
                r = q.get(k)
                z = vec[v]
                diff = z - ref
                original = diff.sum()
                chance = sig @ diff
                # 滚动规则是另一种实验，不能挪用静态网格对它作校正。
                row = dict(
                    tag=k,
                    test=name,
                    ref=base,
                    delta=original,
                    positive=int((diff > 1e-11).sum()),
                    single=np.mean(chance >= original - 1e-10),
                    grid=np.mean(dest >= original - 1e-10)
                    if not isinstance(r, dict)
                    else np.nan,
                    variants=len(x),
                    signs=len(chance),
                    best=dest[0],
                )
                rows.append(row)
                samples.append(
                    dict(
                        tag=k,
                        test=name,
                        ref=base,
                        **{f"q{j}": n for j, n in enumerate(diff, 1)},
                    )
                )
    return dict(
        multiple=pd.DataFrame(rows),
        by_quarter=pd.DataFrame(samples),
        envelope=pd.DataFrame(envelope),
    )


def bootstrap(a, q, reps=10000, dual=None):
    """同日历成对抽样。三个月移动块，保持块内路径，不重选、不声称为盲测。"""
    rng = np.random.default_rng(2026122005)
    observed = {k: sim(a.tape, r)[0] for k, r in q.items()}
    observed.update(dual or {})
    data = {}
    rows = []
    for k, d in observed.items():
        gross = d.nav / d.nav.shift(fill_value=1)
        m = (
            pd.DataFrame(
                dict(
                    day=1,
                    r=gross - 1,
                    sq=(gross - 1) ** 2,
                    g=np.log(gross),
                    sold=d.sold,
                    w=d.won,
                )
            )
            .groupby(d.index // 100)
            .sum()
        )
        z = m.to_numpy()
        if not data:
            order = (
                rng.integers(0, len(m) - 2, size=(reps, (len(m) + 2) // 3))[:, :, None]
                + np.arange(3)
            ).reshape(reps, -1)[:, : len(m)]
        n, r, sq, g, sold, w = z[order].sum(axis=1).T
        sig = np.sqrt(np.maximum(0.0, (sq - r * r / n) * 242 / (n - 1)))
        data[k] = dict(
            sharpe=(r * 242 / n) / np.maximum(sig, 1.0e-12),
            vol=sig,
            log=g,
            win=w / np.maximum(sold, 1),
        )
    for target in ("v4", "D2", "W", "S"):
        for k, r in data.items():
            if k == target:
                continue
            for key, z in r.items():
                x = z - data[target][key]
                low, mid, h = np.quantile(x, [0.025, 0.50, 0.975])
                rows.append(
                    dict(
                        base=target,
                        tag=k,
                        metric=key,
                        reps=reps,
                        low=low,
                        median=mid,
                        high=h,
                        positive=np.mean(x > 1.0e-10),
                    )
                )
    return pd.DataFrame(rows)
