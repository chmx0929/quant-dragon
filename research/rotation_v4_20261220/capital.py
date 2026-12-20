"""调拨阈值的连续性检查。冻结方案后比较不同决策宽度和多个过去窗口。"""

from __future__ import annotations

from dataclasses import replace
from itertools import product

import numpy as np
import pandas as pd
from numba import get_num_threads, njit, prange

from . import (
    catalog,
    challenge,
    correction,
    effects,
    grid,
    inputs,
    integrity,
    ledger,
    oracle,
    storage,
)
from . import engine as e
from . import (
    population as pop,
)
from . import rules as r
from .inputs import DIRECT, FIRST

VIEWS = ((4,), (10,), (20,), (5, 10, 20), tuple(range(8, 13)), tuple(range(1, 21)))
WIDTHS = (0, 5, 10, 20, 40, 80)
POWER = [*range(-45, 0, 5), *range(5, 50, 5)]
WINDOWS = [
    (20110101, 20170101, "matched"),
    (20170101, 20230101, "matched"),
    (FIRST, 0, "matched"),
    (FIRST, 0, "direct"),
    (FIRST, 0, "joint_late"),
    (DIRECT, 0, "matched"),
]
SMOOTH = (3, 20, 25)
HARD = (1, 0, 25)
EQUAL = (1, 0, 0)
SETTINGS = tuple([EQUAL] + list(product(range(len(VIEWS)), WIDTHS, POWER)))


def funds(data, settings, delta=0.0):
    """每一列只用截至该日的市况及严格早于当天的活跃度。"""
    history = data.feed.hist
    market = data.feed.m[:, 1] * 100 + delta
    views = [(history[:, np.array(fields) - 1] > 0).mean(axis=1) for fields in VIEWS]
    intensity = {
        x: np.clip(0.5 + market / (2.0 * x), 0, 1) if x else (market >= 0).astype(float)
        for x in WIDTHS
    }
    positions = np.asarray(
        [
            np.rint(50 + power * (1 - 2 * views[k] * intensity[width]))
            for k, width, power in settings
        ],
        dtype=np.int32,
    )
    assert positions.min() >= 5 and positions.max() <= 95
    return positions


def daily(data, p, values):
    """转为现有慢速复核可读取的生效日期表，只有重新调拨的晚上才消耗权重。"""
    change = np.r_[True, values[1:] != values[:-1]]
    return {
        int(day): replace(p, funds=r.Funds(0, int(w), int(w)))
        for day, w in zip(data.days[change], values[change], strict=True)
    }


@njit(cache=True, parallel=True)
def test(t, signals, books, weights, index, lo, mode, lag, ev, out):
    stats = np.empty((len(index), e.NSTAT))
    days = np.zeros((0, 0))
    log = np.zeros((0, 0, 0))
    for j in prange(len(index)):
        source = inputs.Feed(
            t, signals[0], signals[1], signals[2], signals[3], signals[4]
        )
        e.trade(
            source,
            books,
            weights,
            index[j],
            lo,
            len(t.day),
            mode,
            lag,
            ev,
            stats[j],
            days,
            log,
            log,
            out[j],
        )
    return stats


def band(data, p, alloc, start, mode):
    count = len(data.days) - data.lo(start)
    paths = np.empty((len(alloc), count))
    books = np.repeat(np.array([[p.left, p.right]], np.int32), 91, axis=0)
    w = np.array([r.Funds(0, j, j) for j in range(5, 96)], np.int32)
    a = test(
        data.t,
        data.feed[1:],
        books,
        w,
        alloc - 5,
        data.lo(start),
        *e.mode_arg(mode),
        e.faults(data.t),
        paths,
    )
    return a, paths


def ledger_checks(data, tag, p, raw):
    shifts = []
    samples = []
    years = []
    checks = []
    for kind, config in (("binary", HARD), ("smooth", SMOOTH), ("original", None)):
        policy = daily(data, p, funds(data, [config])[0]) if config else p
        base = e.run(data, policy)
        s, g, ba, ll = base
        for y in ledger.annual(tag, ledger.record(g)):
            years.append(dict(kind=kind, **y))
        for mode in ("matched", "joint_late"):
            checks.append(
                dict(
                    tag=tag,
                    kind=kind,
                    mode=mode,
                    **oracle.verify(data, policy, raw, mode=mode),
                )
            )
        if kind == "smooth":
            integrity.prefix(data, policy, "matched")
        f = effects.attr(data, base)
        for i in np.flatnonzero(g.reset.to_numpy() > 0):
            row = data.lo() + i
            plan = (
                p
                if not config
                else policy[max(key for key in policy if key <= data.days[row])]
            )
            if not config:
                times = {0: p}
            else:
                times = policy.copy()
            times[int(data.days[row])] = replace(plan, funds=r.Funds())
            if row + 1 < len(data.days):
                times.setdefault(int(data.days[row + 1]), plan)
            alt = e.run(data, times)
            np.testing.assert_array_equal(alt[1].nav.iloc[: i + 1], g.nav.iloc[: i + 1])
            gap = f - effects.attr(data, alt)
            assert abs(gap.sum() - np.log1p(s.gain) + np.log1p(alt[0].gain)) < 1e-9
            samples.append(
                dict(
                    tag=tag,
                    kind=kind,
                    day=data.days[row],
                    symbol=data.names[data.t.code[row]],
                    weight=g.left_w.iloc[i],
                    market=100 * data.feed.m[row, 1],
                    active=data.feed.hist[row, 9] > 0,
                    delta=gap.sum(),
                    direct=gap[row].sum(),
                    chain=gap[row + 1 :].sum(),
                    gain=alt[0].gain,
                    dd=alt[0].dd,
                    sharpe=alt[0].sharpe,
                )
            )
        if config:
            for points in (-10, -5, -1, 0, 1, 5, 10):
                weights = funds(data, [config], points)
                z, path = band(data, p, weights, FIRST, "matched")
                if points == 0:
                    np.testing.assert_allclose(z[0], s.to_numpy(), atol=1e-10)
                    np.testing.assert_allclose(
                        np.cumprod(1 + path[0]), g.nav, atol=1e-10
                    )
                shifts.append(
                    dict(
                        tag=tag,
                        kind=kind,
                        delta=points,
                        **dict(zip(e.FIELDS, z[0], strict=True)),
                    )
                )
    return samples, shifts, years, checks


def run(data, old, raw):
    inputs.check()
    models = {
        **catalog.from_archive(("H10", "H0", "KK4", "J")),
        **{k: v for k, v in challenge.focus().items() if k in ("U80", "T30")},
    }
    labels, q, stats, dates, offset = pop.contrib(data)
    baseline = np.ascontiguousarray(q[:, labels.index("KK4")])
    bench = {k: stats.loc[k, e.FIELDS].to_numpy(dtype=float) for k in [*r.OLD, "H10"]}
    env = storage.get("correction", "envelope")
    cols = [m + t for m in pop.MEASURES for t in ("", "_unit")]
    floor = env[cols].to_numpy().T.reshape(2, 2, -1).copy(order="C")
    known = storage.get("correction", "quarterly")
    all_tags = list(known[known.metric == "log"].tag)
    quarter = np.stack(
        [
            known[known.metric == metric]
            .set_index("tag")
            .loc[all_tags, ["q" + str(d) for d in dates]]
            .to_numpy()
            for metric in pop.MEASURES
        ]
    )
    quarter[:, [all_tags.index(k) for k in labels]] = q
    new = challenge.candidates()
    from . import batch

    stat, path = batch.frame(data, new, save=True)
    quarter[:, [all_tags.index(k) for k in new]] = pop.columns(
        path, offset, stat.vol.to_numpy()
    )
    count = storage.get("correction", "totals")
    base = storage.get("correction", "probabilities")
    examples = []
    peaks = []
    scope = []
    parts = []
    for start, end, mode in WINDOWS:
        sample = old if start == 20110101 else data
        if end:
            sample = sample.trim(end)
        before = funds(sample, SETTINGS)
        for k, p in models.items():
            z, path = band(sample, p, before, start, mode)
            tbl = pd.DataFrame(z, columns=e.FIELDS)
            shape = pd.DataFrame(SETTINGS, columns=["view", "width", "power"])
            table = pd.concat([shape, tbl], axis=1).assign(
                tag=k, mode=mode, origin=start
            )
            parts.append(table)
            if k in ("H10", "H0", "T30"):
                np.testing.assert_allclose(
                    z[SETTINGS.index(HARD)],
                    e.run(sample, p, start, mode)[0].to_numpy(),
                    atol=1e-10,
                )
            if k == "J":
                np.testing.assert_allclose(
                    z[0], e.run(sample, p, start, mode)[0].to_numpy(), atol=1e-10
                )
            if start != FIRST or mode != "matched":
                continue
            x = pop.columns(path, offset, z[:, 5])
            np.testing.assert_allclose(x[0].sum(axis=1), np.log1p(z[:, 0]), atol=1e-9)
            np.testing.assert_allclose(x[1].sum(axis=1), z[:, 4], atol=1e-9)
            pop.add(x, baseline, floor, min(12, get_num_threads()))
            scope.append(dict(tag=k, **pop.counts(z, bench)))
            for how, v in (
                ("gain", z[:, 0]),
                ("sr", z[:, 4]),
                ("main", grid.value(z, len(offset))),
            ):
                peaks.append(dict(how=how, **table.iloc[v.argmax()].to_dict()))
            examples.append((k, x[:, SETTINGS.index(SMOOTH)]))
        print("资金渐变", start, mode, flush=True)
    exposure = pd.DataFrame(scope)
    count.loc[0, exposure.columns[1:]] += exposure.iloc[:, 1:].sum().astype(int)
    report = pd.DataFrame(correction.family(all_tags, quarter, floor))
    assert (report.adjusted >= base.adjusted - 1e-10).all()
    assert (
        abs(
            np.expm1(floor[0, 0, 0])
            - max(
                storage.get("correction", "peaks").gain.max(),
                pd.DataFrame(peaks).gain.max(),
            )
        )
        < 1e-8
    )
    # 同样的比较程序，参照仍保持原版本。
    extra = [k + "_smooth" for k, _ in examples]
    series = np.concatenate(
        [quarter, np.stack([x for _, x in examples], axis=1)], axis=1
    )
    sm = list(correction.family(all_tags + extra, series, floor, extra))
    dips = []
    changes = []
    comparison = []
    proof = []
    for k, p in models.items():
        items, movement, annual, checks = ledger_checks(data, k, p, raw)
        dips.extend(items)
        changes.extend(movement)
        comparison.extend(annual)
        proof.extend(checks)
    return dict(
        scope=exposure,
        grid=pd.concat(parts, ignore_index=True),
        peaks=pd.DataFrame(peaks),
        totals=count,
        probabilities=pd.concat([report, pd.DataFrame(sm)], ignore_index=True),
        envelope=pd.DataFrame(floor.reshape(4, -1).T, columns=cols),
        reset=pd.DataFrame(dips),
        shift=pd.DataFrame(changes),
        annual=pd.DataFrame(comparison),
        proof=pd.DataFrame(proof),
    )
