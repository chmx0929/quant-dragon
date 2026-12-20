"""共同自然月分块重采样和选后反证。不同区间存在重叠，不能当成多次独立试验。"""

from __future__ import annotations

from hashlib import sha256

import numpy as np
import pandas as pd
from numba import njit, prange

from . import basis as b
from . import catalog as cat
from . import multiple, reports, suite

PIN = "f19f1c65481a157c3ddbc8fe59c868f376c22229fdb904ccf4a66b48fdd93312"
COLUMNS = ("gain", "dd", "win", "sharpe", "vol")
ANCHOR = ("W", "K", "Original", "GK", "v4", "K15W")


def budget(g):
    """保留月内峰谷、期末、逐日边际收益的前两阶和、真实平仓数及时间。"""
    out = []
    prev = 1.0
    for _, v in g.groupby(g.index // 100):
        path = np.r_[1.0, v.nav.to_numpy() / prev]
        r = path[1:] / path[:-1] - 1.0
        out.append(
            (
                path[-1],
                path.max(),
                path.min(),
                (1 - path / np.maximum.accumulate(path)).max(),
                r.sum(),
                (r**2).sum(),
                v.sold.sum(),
                v.won.sum(),
                len(r),
            )
        )
        prev = v.nav.iloc[-1]
    return np.array(out, float)


@njit(cache=True, parallel=True)
def draw(rows, ix):
    out = np.zeros((len(rows), len(ix), 5))
    for k in prange(len(rows)):
        for j in range(len(ix)):
            nav = peak = 1.0
            dd = mu = sq = trades = wins = n = 0.0
            for i in ix[j]:
                v = rows[k, i]
                dd = max(dd, v[3], 1.0 - nav * v[2] / peak)
                peak = max(peak, nav * v[1])
                nav *= v[0]
                mu += v[4]
                sq += v[5]
                trades += v[6]
                wins += v[7]
                n += v[8]
            vol = np.sqrt(max(0.0, (sq - mu * mu / n) * 242 / (n - 1)))
            out[k, j, 0] = nav - 1
            out[k, j, 1] = dd
            out[k, j, 2] = wins / max(trades, 1)
            out[k, j, 3] = mu * 242 / n / max(1.0e-11, vol)
            out[k, j, 4] = vol
    return out


def index(m, span, num=10000):
    rng = np.random.default_rng(2026122070 + span)
    starts = rng.integers(0, m, size=(num, (m + span - 1) // span))
    return ((starts[:, :, None] + np.arange(span)) % m).reshape(num, -1)[:, :m].copy()


def metrics(value):
    return {
        k + "_" + z: v
        for k, y in zip(
            COLUMNS, np.quantile(value, [0.025, 0.5, 0.975], axis=0).T, strict=True
        )
        for z, v in zip(("p025", "median", "p975"), y, strict=True)
    }


def sample(paths, mode):
    names = list(paths)
    z = np.stack([budget(paths[k]) for k in names])
    n = z.shape[1]
    whole = draw(z, np.arange(n)[None, :])[:, 0]
    table = suite.table("annual", "accounts")
    m = table[
        (table.origin == b.G) & (table.year == 0) & (table["mode"] == mode)
    ].set_index("tag")
    np.testing.assert_allclose(
        m.loc[names, list(COLUMNS)].to_numpy(), whole, rtol=1e-9, atol=1.0e-10
    )
    out = []
    contrasts = []
    robust = []
    for size in (1, 3, 6):
        ix = index(n, size)
        v = draw(z, ix)
        # 对首个和末个抽样做不压缩的独立逐日验证。
        for k in (0, len(names) - 1):
            g = paths[names[k]]
            ordered = pd.DataFrame(
                dict(r=g.nav / g.nav.shift(fill_value=1.0) - 1, sold=g.sold, won=g.won)
            )
            months = [x for _, x in ordered.groupby(ordered.index // 100)]
            for h in (0, -1):
                x = pd.concat([months[i] for i in ix[h]])
                nav = np.r_[1.0, (1.0 + x.r).cumprod()]
                vol = x.r.std() * np.sqrt(242)
                expect = [
                    nav[-1] - 1,
                    (1 - nav / np.maximum.accumulate(nav)).max(),
                    x.won.sum() / x.sold.sum(),
                    x.r.mean() * 242 / vol,
                    vol,
                ]
                np.testing.assert_allclose(v[k, h], expect, atol=1.0e-10)
        for k, name in enumerate(names):
            out.append(
                dict(tag=name, mode=mode, block=size, draws=len(ix), **metrics(v[k]))
            )
            for ref in ANCHOR:
                if ref == name:
                    continue
                delta = v[k] - v[names.index(ref)]
                row = dict(
                    tag=name, mode=mode, reference=ref, block=size, draws=len(ix)
                )
                for j, title in enumerate(COLUMNS):
                    better = delta[:, j] * (-1 if title in ("dd", "vol") else 1)
                    row[title + "_up"] = np.mean(better > 1.0e-10)
                    row[title + "_tie"] = np.mean(np.abs(better) <= 1.0e-10)
                row["all"] = np.mean(
                    (delta[:, 0] > 1.0e-10)
                    & (delta[:, 1] < -1.0e-10)
                    & (delta[:, 2] > 1.0e-10)
                )
                contrasts.append(dict(**row, **metrics(delta)))
    keys = np.array(
        [int(k) for k in dict.fromkeys(next(iter(paths.values())).index // 100)]
    )
    for count in (1, 3):
        leftout = np.array(
            [
                np.delete(np.arange(n), np.s_[j : j + count])
                for j in range(n + 1 - count)
            ]
        )
        values = draw(z, leftout)
        for j, name in enumerate(names):
            for h in range(values.shape[1]):
                robust.append(
                    dict(
                        tag=name,
                        mode=mode,
                        duration=count,
                        first=keys[h],
                        last=keys[h + count - 1],
                        **dict(zip(COLUMNS, values[j, h], strict=True)),
                    )
                )
    return pd.DataFrame(out), pd.DataFrame(contrasts), pd.DataFrame(robust)


def run(a, f, q, opts):
    assert (
        sha256(
            (b.HERE / "INFERENCE_PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    q, opts = cat.extend(q, opts, f)
    samples = []
    for mode in ("matched", "joint"):
        paths = {
            tag: reports.view(a, q, opts, tag, b.G, mode)[0]
            for tag in cat.names(q, opts)
            if mode == "matched" or tag in cat.PROBES
        }
        samples.append(sample({k: paths[k] for k in cat.PROBES}, mode))
        if mode == "matched":
            labels = multiple.quarter(next(iter(paths.values())).index)
            dates = [str(k // 4) + "Q" + str(k % 4 + 1) for k in np.unique(labels)]
            curves = pd.DataFrame(
                {
                    k: multiple.collect(g.index, g.nav.to_numpy())
                    for k, g in paths.items()
                },
                index=dates,
            ).T.rename_axis("tag")
    result = {
        k: pd.concat(v, ignore_index=True)
        for k, v in zip(
            ("intervals", "paired", "leaveout"), zip(*samples, strict=True), strict=True
        )
    }
    result.update(multiple.full(a, q, opts, curves))
    return result, {"maxima", "paired", "leaveout"}
