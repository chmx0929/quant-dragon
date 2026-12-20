"""对配对的历史路径按月循环分块。包括月内峰谷和按清仓月统计的胜负，避免只按月末计算回撤。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from . import catalog
from . import engine as e
from .inputs import DIRECT, FIRST

COUNT = 20000
SEED = 2026122001
VERSIONS = (
    (FIRST, "matched"),
    (FIRST, "direct"),
    (FIRST, "joint_late"),
    (DIRECT, "matched"),
)
CASES = ("log", "win", "sharpe", "dd")
REFERENCES = (*catalog.OLD, "H0", "H_serial", "H75")


def packs(g):
    prefix = g.nav.shift(fill_value=1.0)
    daily = g.nav / prefix - 1.0
    items = []
    for k, v in g.groupby(g.index // 100):
        a = daily.loc[v.index].to_numpy()
        y = np.log1p(a).cumsum()
        top = np.maximum.accumulate(np.maximum(y, 0.0))
        items.append(
            [
                len(v),
                a.sum(),
                a @ a,
                v.n.sum(),
                v.win.sum(),
                y[-1],
                max(0.0, y.max()),
                min(0.0, y.min()),
                (top - y).max(),
            ]
        )
    return np.array(items)


@njit(cache=True, parallel=True)
def measures(q, ix):
    n = len(ix)
    out = np.empty((len(q), n, 4))
    for key in prange(len(q)):
        monthly = q[key]
        for j in range(n):
            end = peak = draw = sd = sq = total = wins = closed = 0.0
            for k in ix[j]:
                row = monthly[k]
                total += row[0]
                sd += row[1]
                sq += row[2]
                wins += row[4]
                closed += row[3]
                draw = max(draw, row[8], peak - end - row[7])
                peak = max(peak, end + row[6])
                end += row[5]
            vol = np.sqrt(max(0.0, (sq - sd * sd / total) / (total - 1.0)))
            out[key, j, 0] = end
            out[key, j, 1] = wins / closed if closed > 0 else np.nan
            out[key, j, 2] = (
                np.sqrt(242.0) * sd / total / vol if vol > 1e-11 else np.nan
            )
            out[key, j, 3] = 1.0 - np.exp(-draw)
    return out


def samples(n, span):
    rng = np.random.default_rng(SEED + n * 100 + span)
    v = rng.integers(0, n, size=(COUNT, (n + span - 1) // span), dtype=np.int32)
    return np.ascontiguousarray(
        ((v[:, :, None] + np.arange(span, dtype=np.int32)) % n).reshape(COUNT, -1)[
            :, :n
        ]
    )


def intervals(z, point):
    for i, v in enumerate(CASES):
        a = z[:, i]
        a = a[np.isfinite(a)]
        q = np.quantile(a, [0.025, 0.05, 0.50, 0.95, 0.975])
        pos = ((a < -1e-10) if v == "dd" else (a > 1e-10)).mean()
        yield dict(
            metric=v,
            observed=point[i],
            count=len(a),
            p025=q[0],
            p05=q[1],
            median=q[2],
            p95=q[3],
            p975=q[4],
            favorable=pos,
        )


def blocks(data, plans):
    labels = list(plans)
    records = []
    raw = []
    months = []
    for start, mode in VERSIONS:
        x = []
        a = []
        for tag, p in plans.items():
            s, g, _, _ = e.run(data, p, start=start, mode=mode)
            x.append(packs(g))
            a.append([np.log1p(s.gain), s.win, s.sharpe, s.dd])
        q = np.array(x)
        n = q.shape[1]
        real = measures(q, np.arange(n, dtype=np.int32)[None, :])[:, 0]
        np.testing.assert_allclose(a, real, atol=1e-9, rtol=1e-10)
        for span in (1, 3, 6):
            desc = dict(origin=start, mode=mode, months=n, span=span)
            ix = samples(n, span)
            v = measures(q, ix)
            for i, tag in enumerate(labels):
                for row in intervals(v[i], real[i]):
                    raw.append(dict(**desc, tag=tag, **row))
                if tag in catalog.OLD:
                    continue
                for ref in REFERENCES:
                    if ref == tag or ref not in labels:
                        continue
                    j = labels.index(ref)
                    for row in intervals(v[i] - v[j], real[i] - real[j]):
                        records.append(dict(**desc, tag=tag, against=ref, **row))
        labels_month = np.unique(g.index // 100)
        for i, tag in enumerate(labels):
            for m, d in zip(labels_month, q[i], strict=True):
                months.append(
                    dict(
                        tag=tag,
                        origin=start,
                        mode=mode,
                        month=m,
                        log=d[5],
                        n=d[3],
                        w=d[4],
                        dd=1.0 - np.exp(-d[8]),
                    )
                )
    return dict(
        differences=pd.DataFrame(records),
        absolute=pd.DataFrame(raw),
        monthly=pd.DataFrame(months),
    )


def run(data):
    return blocks(data, catalog.from_archive(catalog.EXTRA))
