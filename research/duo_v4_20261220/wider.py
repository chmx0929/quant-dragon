"""扩大买卖参数后先分组保留单仓，再交叉全部代表。与原 729 组的完整配对分开。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import engine, priority
from research.multi_v4_20261220.rules import SCENES

from . import basis as b
from . import kernel as h
from . import surface as su

GAPS = (0, 5, 10, 20, 30, 40)
RAISE = ((0, 0), (10, 1), (25, 1), (25, 2), (40, 1), (40, 2), (60, 2))
DIMS = (GAPS, GAPS, (4, 5, 6, 7, 8), (2, 3, 4, 5, 6), (0, 1, 2, 3, 4), RAISE)
TERMS = tuple((*p[:5], *p[5]) for p in product(*DIMS))
SHARES = np.arange(1, 20) / 20.0
PIN = "e64465d4570907188d0e3bf8bafdf0c01adbe59d7df37f2f2a8f2c6f5b47df14"


def score(d, n):
    r = d[:, 19]
    v = d[:, 5]
    b0 = d[:, 18]
    g = d[:, 11]
    h0 = np.log1p(d[:, 1]) * 242 / n
    dd = d[:, 2]
    p = (d[:, 3] * d[:, 4] + 5) / (d[:, 4] + 10)
    return (
        0.50 * d[:, 6]
        + 0.15 * r / (b0 + 0.04)
        + 0.20 * g / (v + 0.03)
        + 0.15 * h0 / (dd + 0.05)
        + 0.30 * h0
        + 1.50 * (p - 0.5)
        - dd
    )


def singles(t, book, s, ref, nb, window, log):
    n = len(t.day) - s
    delta = []
    ok = np.ones(len(book), bool)
    for mode in b.MODES:
        z = engine.grid(
            t, book, s, len(t.day), SCENES.index(mode), np.arange(len(engine.FIELDS))
        )
        x = score(z, n)
        assert np.isfinite(x).all()
        ok &= z[:, 4] * 242 >= n * 8
        delta.append(x - x[ref])
        log.append(
            dict(
                window=window,
                mode=mode,
                first=t.day[s],
                last=t.day[-1],
                days=n,
                rules=len(book),
                best_sr=z[:, 6].max(),
                best_gain=z[:, 1].max(),
                sha256=su.fingerprint(z),
            )
        )
    total = np.min(delta, axis=0) * 0.6 + np.mean(delta, axis=0) * 0.4
    num = total.copy()
    den = np.ones(len(book))
    for k in nb.T:
        mask = (k >= 0) & ok[k]
        num[mask] += total[k[mask]]
        den[mask] += 1
    return np.where(ok, num / den, -1e6), total


def prune(labels, params, q, smooth, center, window, selected):
    keep = []
    names = []
    for i, name in enumerate(labels):
        lo = i * len(params)
        hi = (i + 1) * len(params)
        idx = np.arange(lo, hi)
        # 各组原先的编号从小到大，分数相同时保留第一个。
        orig = lo + params.index(b.shape(q[name]))
        rows = np.asarray(params)
        classes = ((rows[:, 2] * 10 + rows[:, 3]) * 2 + (rows[:, 0] > 10)) * 2 + (
            rows[:, 1] > 10
        )
        unique = {orig}
        for z in np.unique(classes):
            ix = idx[classes == z]
            winner = ix[np.argmax(smooth[ix])]
            if smooth[winner] > -1e4:
                unique.add(int(winner))
        for j in sorted(unique):
            selected.append(
                dict(
                    window=window,
                    idx=len(keep),
                    family=name,
                    offset=j,
                    original=j == orig,
                    center=center[j],
                    near=smooth[j],
                    **b.change(q[name], params[j - lo])._asdict(),
                )
            )
            names.append(name)
            keep.append(j)
    return np.array(keep), np.array(names)


def pair_grid(t, book, s, ref, weights, mode_list):
    m = len(book)
    sums = np.zeros((m, m, len(weights)))
    low = np.full_like(sums, 1e6)
    results = {}
    for mode in mode_list:
        raw, ix, months = h.pool(t, book, s, mode)
        z, distinct, ok = h.pairs(raw, months, len(t.day) - s, weights)
        assert np.isfinite(z).all()
        su.update(sums, low, ok, z, ix, z[ix[ref], ix[ref], len(weights) // 2, 0])
        results[mode] = su.fingerprint(z, ix, distinct, ok)
        if mode == "matched":
            diverse = distinct[ix[:, None], ix[None, :]]
            best = su.extremes(z, ix)
        del z
    score = sums * (0.4 / len(mode_list)) + 0.6 * low
    return score, su.smooth(score, np.empty((m, 0), np.int32)), diverse, best, results


def choose(
    score, near, diverse, best, window, names, positions, labels, weights, picks
):
    def collect(z, desc):
        if z is None:
            return
        i, j, k = z
        picks.append(
            dict(
                window=window,
                kind=desc,
                left=i,
                right=j,
                part=k,
                share=weights[k],
                li=positions[i],
                ri=positions[j],
                family=names[i] + names[j],
                center=score[z],
                near=near[z],
                diverse=bool(diverse[i, j]),
            )
        )

    collect(su.top(near), "balanced")
    collect(su.top(near, diverse), "diverse")
    z = su.top(near[:, :, len(weights) // 2 : len(weights) // 2 + 1])
    if z is not None:
        collect((*z[:2], len(weights) // 2), "half")
    for i, k in enumerate(("score", "gain", "min_dd", "sr")):
        collect(tuple(map(int, best[best[:, i, 0].argmax(), i, 1:])), "peak_" + k)
    for a, first in enumerate(labels):
        for second in labels[a:]:
            mask = (names[:, None] == first) & (names[None, :] == second)
            collect(su.top(near, mask), "group_" + first + second)


def execute(a, q):
    assert (
        sha256(
            (b.HERE / "EXPANSION.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    assert len(TERMS) == 31500
    labels = b.FRONT
    spans = tuple(len(x) for x in DIMS)
    nb = su.neighborhood(spans, len(labels))
    rules = [b.change(q[k], shape) for k in labels for shape in TERMS]
    t, book = b.block(a, rules)
    ref = TERMS.index(b.shape(q["W"]))
    picks, selected, log, calcs = [], [], [], []
    for w in b.WINDOWS:
        v, s = b.train(t, w)
        smooth, center = singles(v, book, s, ref, nb, w, log)
        take, names = prune(labels, TERMS, q, smooth, center, w, selected)
        target = int(np.flatnonzero(take == ref)[0])
        val, near, diverse, best, hashes = pair_grid(
            v, book[take], s, target, SHARES, b.MODES
        )
        choose(val, near, diverse, best, w, names, take, labels, SHARES, picks)
        calcs.append(
            dict(
                window=w,
                accounts=len(take),
                positions=len(take) * (len(take) - 1) // 2 * len(SHARES),
                eligible=int((near > -1000).sum()),
                positive=int((near > 1e-10).sum()),
                **hashes,
            )
        )
        print(
            "扩大区间",
            w,
            len(take),
            len(take) * (len(take) - 1) // 2 * len(SHARES),
            flush=True,
        )
    return dict(
        wide_picks=pd.DataFrame(picks),
        wide_solos=pd.DataFrame(selected),
        wide_log=pd.DataFrame(log),
        wide_pairs=pd.DataFrame(calcs),
    )


def choices(picks, solo):
    rules = {
        (r.window, r.idx): priority.view([getattr(r, k) for k in b.Rule._fields])
        for r in solo.itertuples()
    }

    def get(row):
        return b.Pair(
            rules[row.window, row.left], rules[row.window, row.right], row.share
        )

    opts = {
        "wide_" + r.kind: get(r) for r in picks[picks.window.eq("reg")].itertuples()
    }
    for kind in ("balanced", "diverse", "group_WK", "group_WG", "group_KG"):
        seq = {
            r.window: get(r)
            for r in picks[
                picks.kind.eq(kind) & picks.window.isin(b.EFFECTIVE)
            ].itertuples()
        }
        if seq.keys() == b.EFFECTIVE.keys():
            opts["wide_rolling_" + kind] = b.rolling(seq)
            opts["wide_frozen_" + kind] = b.rolling(seq, True)
    return opts
