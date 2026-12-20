"""分支候选压力、同日报价扰动和追加全池的多重比较。"""

from __future__ import annotations

import numpy as np
from scipy.stats import qmc
from threadpoolctl import threadpool_limits

from . import (
    ballot,
    catalog,
    inputs,
    multiplicity,
    pair,
    secondary,
    storage,
)
from . import common as c
from . import rules as r
from . import (
    sensitivity as s,
)


def stack(a, b):
    x = np.stack([a, b], axis=1).astype(np.int32)
    assert np.all(x[:, 0, 29:] == x[:, 1, 29:])
    return np.ascontiguousarray(
        x[:, :, :58].reshape(len(x), 2, 2, 29)
    ), np.ascontiguousarray(x[:, :, 58:])


def wiggle(src, out):
    arms = pair.components()
    base = c.base(src)
    for b in (inputs.FIRST, inputs.DIRECT):
        z0 = {
            tag: c.stats(src, tag, base[tag], b).to_numpy()[None, :]
            for tag in ("L45_U", "L35", "J")
        }
        for label, q in s.keypoints():
            refs = {k: s.roll(src, k, base[k], b, q) for k in z0}
            for tag, branches in arms.items():
                pars = stack(*(s.jitter(p, q) for p in branches))
                y = secondary.batch(src, pars, b)[:, :21]
                s.record(
                    out["jitter"], y, None, tag=tag, start=b, base="raw", case=label
                )
                for k, x in refs.items():
                    s.record(out["jitter"], y, x, tag=tag, start=b, base=k, case=label)
                    s.record(
                        out["jitter"],
                        y,
                        z0[k],
                        tag=tag,
                        start=b,
                        base=k + "_fixed",
                        case=label,
                    )
        for label, wide in (("small", False), ("large", True)):
            noise = qmc.Sobol(r.DIM, seed=77411 + int(wide)).random_base2(12)
            for tag, branches in arms.items():
                pars = stack(
                    *(ballot.tests(r.vector(p)[None, :], noise, wide) for p in branches)
                )
                y = secondary.batch(src, pars, b)[:, :21]
                s.record(
                    out["jitter"], y, None, tag=tag, start=b, base="raw", case=label
                )
                for k, x in z0.items():
                    s.record(
                        out["jitter"],
                        y,
                        x,
                        tag=tag,
                        start=b,
                        base=k + "_fixed",
                        case=label,
                    )
    for delta in (-10, -5, -2, -1, 0, 1, 2, 5, 10):
        moved = s.alter(src, delta) if delta else src
        for k, p in pair.read(moved).items():
            for b in (inputs.FIRST, inputs.DIRECT):
                stats = c.stats(moved, k, p, b)
                out["markets"].append(
                    dict(tag=k, start=b, shift=delta, **stats.to_dict())
                )


def grid(src, out):
    g = secondary.grid()
    params = secondary.books(g, catalog.read())
    ref = storage.get("secondary", "grid")
    for b, prefix, n in secondary.PERIODS:
        paths = np.empty((len(g), n))
        for i in range(0, len(g), 1800):
            data = tuple(z[i : i + 1800] for z in params)
            stat, y = secondary.batch(src, data, b, trace=True)
            np.testing.assert_allclose(
                stat[:, 0],
                ref[prefix + "_gain"].iloc[i : i + len(stat)],
                rtol=0,
                atol=1.0e-8,
            )
            log = np.log1p(y)
            np.testing.assert_allclose(
                log.sum(axis=1), np.log1p(stat[:, 0]), atol=1.0e-9
            )
            paths[i : i + len(log)] = log
        base = {}
        for k, p in {**c.base(src), "C45": r.C45}.items():
            nav = c.simulate(src, k, p, b)[1].nav.to_numpy()
            base[k] = np.diff(np.log(np.r_[1.0, nav]))
        with threadpool_limits(limits=5, user_api="blas"):
            multiplicity.evaluate(out, paths, base, b, "secondary")
        # 每个维度单独改动一个或多个水平，报告全部结果而非重新挑一个高点。
        for tag, row in pair.TAGS.items():
            pos = int(row[1:])
            np.testing.assert_allclose(
                paths[pos],
                np.diff(
                    np.log(
                        np.r_[
                            1.0,
                            c.simulate(src, tag, pair.read(src)[tag], b)[1].nav.values,
                        ]
                    )
                ),
                rtol=0,
                atol=1.0e-9,
            )
            ndiff = g.ne(g.loc[pos]).sum(axis=1)
            neighbor = ref[(ndiff <= 1)]
            for key in secondary.KNOBS:
                keep = neighbor[neighbor[key] != g.loc[pos, key]]
                y = keep[
                    [
                        "row",
                        key,
                        prefix + "_gain",
                        prefix + "_dd",
                        prefix + "_sharpe",
                        prefix + "_late_gain",
                        prefix + "_min_gap",
                        "grade",
                    ]
                ].copy()
                y.columns = [
                    "row",
                    "level",
                    "gain",
                    "dd",
                    "sharpe",
                    "late",
                    "min_gap",
                    "grade",
                ]
                out["levels"].append(y.assign(tag=tag, start=b, axis=key))
            for num in (1, 2, 3):
                sub = ref[ndiff == num]
                for name, vals in base.items():
                    gain = sub[prefix + "_gain"]
                    out["neighbors"].append(
                        dict(
                            tag=tag,
                            start=b,
                            diff=num,
                            n=len(sub),
                            baseline=name,
                            above=(gain > np.expm1(vals.sum()) + 1.0e-9).mean(),
                            q05=gain.quantile(0.05),
                            median=gain.median(),
                            q95=gain.quantile(0.95),
                            low=gain.min(),
                        )
                    )


def run(data):
    inputs.check()
    src = c.strict(data)
    out = c.collection()
    wiggle(src, out)
    grid(src, out)
    return c.join(out)
