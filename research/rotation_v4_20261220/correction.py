"""把追加搜索纳入相同季度的共同换号最大值。仅是选择偏差诊断，季度并不独立。"""

from __future__ import annotations

from time import monotonic

import numpy as np
import pandas as pd
from numba import get_num_threads

from research.d2w_v4_20261220 import multiple as exact

from . import (
    batch,
    blocked,
    challenge,
    confirm,
    grid,
    sensitivity,
    storage,
    tiers,
)
from . import engine as e
from . import (
    population as pop,
)
from . import rules as r


def batches():
    for base in grid.BASES:
        for group in tiers.GROUPS:
            yield "tiers", base, group, tiers.setup(base, group)
    yield "blocked", "KK4", "retry", batch.encode([p for _, p in blocked.settings()])
    for group in confirm.GROUPS:
        yield "confirm", "KK4", group, confirm.setup(group)
    chosen = challenge.focus()
    pairs = [
        p
        for k in ("U", "U80", "U80_hold", "T30", "H80", "T_cash")
        for *_, p in sensitivity.neighbors(chosen[k])
    ]
    yield "further", "KK4", "neighbors", batch.encode(pairs)


def family(tags, values, envelope, targets=None):
    """同一组季度符号同时施加到策略和基准。首行是历史实际方向。"""
    sign = exact.signs(15)
    refs = [*r.OLD, "H0", "H10", "U80_hold", "H_serial", "U80_serial"]
    for i, metric in enumerate(pop.MEASURES):
        for name in refs:
            base = values[i, tags.index(name)]
            # 保留每个参照下的原始差值。单位化的全体最大值仅对双K四日计算。
            bound = envelope[i, 0] - sign @ base
            for k in dict.fromkeys(
                targets
                or [*r.OLD, "H0", "H10", "H20", "H75", "H_serial", *confirm.KEYS]
            ):
                if k == name:
                    continue
                v = values[i, tags.index(k)] - base
                observed = v.sum()
                counted = (sign @ v >= observed - 1e-9).mean()
                adj = (bound >= observed - 1e-9).mean()
                assert adj >= counted
                spread = np.linalg.norm(v)
                unit = np.nan
                if name == "KK4" and spread > 1e-11:
                    unit = (envelope[i, 1] >= observed / spread - 1e-9).mean()
                    assert unit >= counted - 1e-4
                yield dict(
                    tag=k,
                    reference=name,
                    metric=metric,
                    delta=observed,
                    above=(v > 1e-9).sum(),
                    below=(v < -1e-9).sum(),
                    flat=(abs(v) <= 1e-9).sum(),
                    worst=v.min(),
                    best=v.max(),
                    without_best=observed - v.max(),
                    raw=counted,
                    adjusted=adj,
                    unit=unit,
                    frontier=bound[0],
                )


def run(data):
    started = monotonic()
    base_tags, old, stats, q, offset = pop.contrib(data)
    bench = {k: stats.loc[k, e.FIELDS].to_numpy(dtype=float) for k in [*r.OLD, "H10"]}
    kk = np.ascontiguousarray(old[:, base_tags.index("KK4")])
    env = storage.get("population", "envelope")
    cols = [m + t for m in pop.MEASURES for t in ("", "_unit")]
    floor = env[cols].to_numpy().T.reshape(2, 2, -1).copy(order="C")
    workers = min(12, get_num_threads())
    models = challenge.candidates()
    labels = base_tags + list(models)
    assert len(labels) == len(set(labels))
    named, paths = batch.frame(data, models, save=True)
    extra = pop.columns(paths, offset, named.vol.to_numpy())
    values = np.concatenate([old, extra], axis=1)
    pop.add(extra, kk, floor, workers)
    annual = storage.get("challenge", "annual")
    check = annual[annual.year == 0].set_index("tag").loc[list(models)]
    np.testing.assert_allclose(extra[0].sum(axis=1), np.log1p(check.gain), atol=1e-9)
    np.testing.assert_allclose(extra[1].sum(axis=1), check.sharpe, atol=1e-9)
    scope = []
    best = []
    for section, base, group, (sides, weights, jobs) in batches():
        acc = {}
        peaks = {}
        key = dict(section=section, family=base, group=group)
        for left in range(0, len(jobs), pop.BLOCK):
            part = jobs[left : left + pop.BLOCK]
            path = np.empty((len(part), len(offset)))
            z = batch.run(
                data.t,
                data.feed[1:],
                sides,
                weights,
                part,
                data.lo(),
                len(data.days),
                0,
                0,
                e.faults(data.t),
                path,
            )
            x = pop.columns(path, offset, z[:, 5])
            np.testing.assert_allclose(x[0].sum(axis=1), np.log1p(z[:, 0]), atol=1e-9)
            np.testing.assert_allclose(x[1].sum(axis=1), z[:, 4], atol=1e-9)
            pop.add(x, kk, floor, workers)
            for k, n in pop.counts(z, bench).items():
                acc[k] = acc.get(k, 0) + n
            for k, a in (
                ("gain", z[:, 0]),
                ("sr", z[:, 4]),
                ("main", grid.value(z, len(offset))),
            ):
                idx = int(a.argmax())
                if k not in peaks or a[idx] > peaks[k]["value"]:
                    peaks[k] = dict(
                        **key,
                        how=k,
                        idx=left + idx,
                        value=a[idx],
                        **dict(zip(e.FIELDS, z[idx], strict=True)),
                    )
        scope.append(dict(**key, **acc))
        best.extend(peaks.values())
        assert acc["positions"] == len(jobs)
        print(
            "追加压力",
            section,
            group,
            len(jobs),
            round(monotonic() - started, 1),
            flush=True,
        )
    all_rows = pd.concat(
        [storage.get("population", "scope").drop(columns="sha"), pd.DataFrame(scope)],
        ignore_index=True,
    )
    for k in ("tiers", "confirm", "blocked", "further"):
        if k == "blocked":
            n = len(storage.get(k, "table"))
        elif k == "further":
            n = (storage.get(k, "changes")["mode"] == "matched").sum()
        else:
            n = storage.get(k, "size").positions.sum()
        assert all_rows[all_rows.section == k].positions.sum() == n
    best = pd.concat(
        [storage.get("population", "peaks"), pd.DataFrame(best)], ignore_index=True
    )
    assert (
        abs(
            max(best.gain.max(), check.gain.max(), stats.gain.max())
            - np.expm1(floor[0, 0, 0])
        )
        < 1e-8
    )
    assert (
        abs(
            max(best.sharpe.max(), check.sharpe.max(), stats.sharpe.max())
            - floor[1, 0, 0]
        )
        < 1e-8
    )
    report = pd.DataFrame(family(labels, values, floor))
    return dict(
        scope=all_rows,
        peaks=best,
        probabilities=report,
        totals=all_rows.select_dtypes("number")
        .sum()
        .to_frame()
        .T.assign(named=len(labels)),
        envelope=pd.DataFrame(floor.reshape(4, -1).T, columns=cols),
        quarterly=pd.concat(
            [
                pd.DataFrame(values[i], columns=["q" + str(n) for n in q]).assign(
                    tag=labels, metric=metric
                )
                for i, metric in enumerate(pop.MEASURES)
            ],
            ignore_index=True,
        ),
    )
