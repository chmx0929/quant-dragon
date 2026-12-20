"""同时为全部主段参数设置计算季度换号最大值。非独立的重复位置照实计数。"""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from time import monotonic

import numpy as np
import pandas as pd
from numba import get_num_threads, njit, prange

from research.d2w_v4_20261220 import multiple as exact

from . import (
    batch,
    catalog,
    cross,
    extension,
    grid,
    guard,
    local,
    matched,
    reselect,
    sensitivity,
    storage,
    wide,
)
from . import engine as e
from . import rules as r

BLOCK = 16384
MEASURES = ("log", "sr")


def programs():
    for base in grid.BASES:
        yield "middle", base, "middle", grid.setup(base, "middle")
        yield "wide", base, "full", grid.setup(base, "full")
        yield "cross", base, "cross", cross.setup(base)
        for group in wide.GROUPS:
            yield "sobol", base, group, wide.make(base, group, wide.WIDE)
        for group in local.GROUPS:
            yield "local", base, group, local.setup(base, group)
        for group in guard.GROUPS:
            yield "guard", base, group, guard.setup(base, group)
        for group in matched.GROUPS:
            yield "matched", base, group, matched.setup(base, group)
        yield "reselect", base, "models", batch.encode(list(reselect.models(base)))
    for group in extension.EXTS:
        yield "continuation", "KK4", group, extension.setup(group)
    models = catalog.from_archive(sensitivity.TAGS)
    yield (
        "sensitivity",
        "KK4",
        "neighbors",
        batch.encode(
            [t[-1] for p in models.values() for t in sensitivity.neighbors(p)]
        ),
    )
    f = storage.get("sensitivity", "funds")
    for k, q in f.groupby("tag", sort=False):
        plans = [
            replace(models[k], funds=r.Funds(*map(int, t)))
            for t in q[list(r.Funds._fields)].itertuples(index=False, name=None)
        ]
        yield "sensitivity", "KK4", "funds_" + k, batch.encode(plans)


def qindex(days):
    a = days // 10000 * 10 + (days // 100 % 100 - 1) // 3 + 1
    v, ix = np.unique(a, return_inverse=True)
    assert len(v) == 15
    return v, ix


@njit(cache=True, parallel=True)
def columns(path, offset, vol):
    n, d = path.shape
    a = np.zeros((2, n, 15))
    for j in prange(n):
        for i in range(d):
            v = path[j, i]
            if v != 0.0:
                a[0, j, offset[i]] += np.log1p(v)
                a[1, j, offset[i]] += v
        scale = 242.0 / d / max(vol[j], 1e-10)
        for i in range(15):
            a[1, j, i] *= scale
    return a


def contrib(data):
    frames = storage.get("catalog", "nav").set_index("day")
    tags = frames.columns.to_list()
    days = data.days[data.lo() :]
    np.testing.assert_array_equal(days, frames.index)
    # 重新从参数复跑，避免存表的 .12g 舍入把同路径差值放大成标准化极值。
    known = storage.get("catalog", "overview").set_index("tag").loc[tags]
    sets = catalog.from_archive(tags)
    p = []
    for k in tags:
        z, g, _, _ = e.run(data, sets[k])
        a = g.nav.to_numpy()
        p.append(a / np.r_[1.0, a[:-1]] - 1)
        np.testing.assert_allclose(a, frames[k], atol=1e-9)
    q, offset = qindex(days)
    a = np.array(p)
    x = columns(a, offset, np.std(a, axis=1, ddof=1) * np.sqrt(242))
    np.testing.assert_allclose(x[0].sum(axis=1), np.log1p(known.gain), atol=1e-9)
    np.testing.assert_allclose(x[1].sum(axis=1), known.sharpe, atol=1e-9)
    return tags, x, known, q, offset


def add(x, base, floor, workers):
    for i in range(2):
        for s in range(2):
            ref = base[i] if s else np.zeros(15)
            panel = exact.envelope(
                x[i], ref, s == 1, floor[i, s].reshape(128, 256), workers
            )
            floor[i, s] = panel.max(0).ravel()


def counts(x, bench):
    limits = grid.okclean(x) & (x[:, 14] >= 3) & (x[:, 15] >= 2) & (x[:, 16] >= 2)
    acc = {"positions": len(x), "active": int(limits.sum())}
    for k, v in bench.items():
        mask = grid.beat(x, v)
        acc["all_" + k] = int(mask.sum())
        acc["strict_" + k] = int((mask & limits).sum())
    return acc


def run(data):
    start = monotonic()
    tags, values, stats, q, offset = contrib(data)
    bench = {k: stats.loc[k, e.FIELDS].to_numpy(dtype=float) for k in [*r.OLD, "H10"]}
    base = np.ascontiguousarray(values[:, tags.index("KK4")])
    lower = np.full((2, 2, 1 << 15), -1e10)
    workers = min(12, get_num_threads())
    add(values, base, lower, workers)
    signs = exact.signs(15)
    for i in range(2):
        raw = values[i]
        d = raw - base[i]
        den = np.linalg.norm(d, axis=1)
        test = np.where(
            (den > 1e-11)[:, None], d / np.maximum(den, 1e-11)[:, None], 0.0
        )
        np.testing.assert_allclose(lower[i, 0], (signs @ raw.T).max(axis=1), atol=1e-9)
        np.testing.assert_allclose(lower[i, 1], (signs @ test.T).max(axis=1), atol=1e-9)
    records = []
    tops = []
    hashes = []
    last = None
    for section, family, group, (sides, weights, jobs) in programs():
        if section != last:
            print(
                section,
                "累计",
                sum(v["positions"] for v in records),
                round(monotonic() - start, 1),
                flush=True,
            )
            last = section
        totals = {}
        peaks = {}
        digest = sha256()
        key = dict(section=section, family=family, group=group)
        for offset0 in range(0, len(jobs), BLOCK):
            chunk = jobs[offset0 : offset0 + BLOCK]
            path = np.empty((len(chunk), len(offset)))
            z = batch.run(
                data.t,
                data.feed[1:],
                sides,
                weights,
                chunk,
                data.lo(),
                len(data.days),
                0,
                0,
                e.faults(data.t),
                path,
            )
            x = columns(path, offset, z[:, 5])
            np.testing.assert_allclose(x[0].sum(1), np.log1p(z[:, 0]), atol=1e-9)
            np.testing.assert_allclose(x[1].sum(1), z[:, 4], atol=1e-9)
            add(x, base, lower, workers)
            for k, n in counts(z, bench).items():
                totals[k] = totals.get(k, 0) + n
            for k, values0 in (
                ("gain", z[:, 0]),
                ("sr", z[:, 4]),
                ("main", grid.value(z, len(offset))),
            ):
                a = values0.argmax()
                if k not in peaks or values0[a] > peaks[k]["value"]:
                    peaks[k] = dict(
                        **key,
                        how=k,
                        idx=int(offset0 + a),
                        value=values0[a],
                        **dict(zip(e.FIELDS, z[a], strict=True)),
                    )
            # 季度累计收益指纹只描述近似相同的路径簇，不替换有效检验次数。
            arr = np.round(x[0], 10)
            arr[arr == 0.0] = 0.0
            digest.update(arr.astype("<f8").tobytes())
            hashes.append(
                pd.util.hash_pandas_object(pd.DataFrame(arr), index=False).to_numpy()
            )
        records.append(dict(**key, **totals, sha=digest.hexdigest()))
        tops.extend(peaks.values())
        assert totals["positions"] == len(jobs)
    samples = pd.DataFrame(records)
    for k in (
        "middle",
        "wide",
        "cross",
        "sobol",
        "local",
        "guard",
        "continuation",
        "matched",
    ):
        v = storage.get(k, "size")
        if "window" in v:
            v = v[v.window == "post"]
        assert samples.loc[samples.section == k, "positions"].sum() == v.positions.sum()
    print(
        "全部主段位置",
        samples.positions.sum(),
        round(monotonic() - start, 1),
        flush=True,
    )
    count = dict(
        grid=int(samples.positions.sum()),
        named=len(tags),
        q_fingerprints=len(np.unique(np.concatenate(hashes))),
    )
    env = pd.DataFrame(
        {
            name + suffix: lower[i, s]
            for i, name in enumerate(MEASURES)
            for s, suffix in enumerate(("", "_unit"))
        }
    )
    quarterly = pd.concat(
        [
            pd.DataFrame(values[i], columns=["q" + str(v) for v in q]).assign(
                tag=tags, metric=metric
            )
            for i, metric in enumerate(MEASURES)
        ],
        ignore_index=True,
    )
    return dict(
        scope=samples,
        totals=pd.DataFrame([count]),
        peaks=pd.DataFrame(tops),
        envelope=env,
        quarterly=quarterly,
    )
