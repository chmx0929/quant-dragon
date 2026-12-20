"""把仓位边界、定额对照和同风险结果与已冻结的主选项分开。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from research.auction_v4_20261219.balance import weighted
from research.auction_v4_20261219.config import MODES
from research.auction_v4_20261219.exposure import scale
from research.auction_v4_20261219.reoffer import policy
from research.auction_v4_20261219.risk import diagnostics, equalize
from research.board_v4_20261220.accounts import daily

from .designs import D2, MAIN, G, R, Rule, S, V, decode
from .sweep import measured, sweep

EDGE = ("D2", "P", "E", "PE", "Best", "Stable", "Balance")
PERIODS = (
    (G, "matched"),
    (G, "direct"),
    (R, "matched"),
    (MAIN, "matched"),
    (MAIN, "direct"),
)
LEVELS = (0.75, 0.85, 0.90, 0.95, 1.0, 1.05, 1.10, 1.15, 1.20, 1.25)


def fixed(lab, r, mult):
    item = lab.make(r)
    original = item[0]
    k = scale(np.full(len(lab.days), mult) * (1.0 - 0.5 * lab.mask))
    return original, (weighted(original, k), item[1][1], k)


def expand(lab, index):
    sizes = [
        *product(
            (1, 2, 3, 4, 5, 7, 10, 14, 20, 30, 40),
            np.arange(1.0, 6.01, 0.25),
            (0.25, 0.5, 0.75, 1.0, 1.25, 1.5),
            (0.90, 1.0),
        )
    ]
    budgets = [lab.budget(x) for x in sizes] + [
        scale(np.full(len(lab.days), v) * (1.0 - 0.5 * lab.mask)) for v in LEVELS
    ]
    matrix = np.ascontiguousarray(np.column_stack(budgets))
    assert matrix.min() > 0 and matrix.max() <= 1.25
    raw = np.array([decode(index[k])[:7] for k in EDGE], np.int32)
    offers = np.array([policy(*r[-2:]) for r in raw], float)
    a = lab.a
    stats = []
    best = []
    simple = []
    surface = []
    base = sizes.index(tuple(D2[7:]))
    w = sizes.index((10, 3.0, 0.75, 1.0))
    top100 = len(sizes) + LEVELS.index(1.0)
    top125 = len(sizes) + LEVELS.index(1.25)
    for start, mode in PERIODS:
        v, n = sweep(
            a.days,
            a.x.bars,
            a.p,
            a.cool,
            a.calm,
            raw,
            offers,
            matrix,
            lab.days.searchsorted(start),
            len(lab.days),
            MODES.index(mode),
        )
        for i, k in enumerate(EDGE):
            b = decode(index[k])
            meta = dict(start=start, mode=mode, tag=k)
            info = pd.DataFrame(sizes, columns=D2._fields[7:])
            info["fixed"] = np.nan
            info = pd.concat(
                [info, pd.DataFrame(dict(fixed=LEVELS))], ignore_index=True
            )
            for j, c in enumerate(("gain", "dd", "score", "guarded")):
                info[c] = v[i, :, j]
            info = info.assign(**meta, n=n[i, 1], w=n[i, 0], win=n[i, 0] / n[i, 1])
            surface.append(info)
            for key, j in [
                ("max_score", v[i, :, 2].argmax()),
                ("max_gain", v[i, :, 0].argmax()),
                ("robust", v[i, :, 3].argmax()),
                ("D2", base),
                ("W", w),
                ("flat", top100),
                ("flat_cap", top125),
            ]:
                entry = info.iloc[j].to_dict()
                best.append(dict(kind=key, **entry))
                item = (
                    lab.make(Rule(*b[:7], *sizes[j]))
                    if j < len(sizes)
                    else fixed(lab, b, LEVELS[j - len(sizes)])
                )
                z, c = measured(item, start, 0, mode)
                np.testing.assert_allclose(z, v[i, j], atol=1e-10)
                np.testing.assert_array_equal(c, n[i])
            simple.append(info.iloc[len(sizes) :])
            sub = info.iloc[: len(sizes)]
            for threshold in ("length", "target", "slope"):
                for name, f in sub.groupby(threshold):
                    stats.append(
                        dict(
                            **meta,
                            variable=threshold,
                            level=name,
                            n=len(f),
                            mid=f.gain.median(),
                            dd=f.dd.median(),
                            high=f.gain.max(),
                            median_score=f.score.median(),
                            best_score=f.score.max(),
                        )
                    )
    return dict(
        edge_all=pd.concat(surface, ignore_index=True),
        edge_stats=pd.DataFrame(stats),
        edge_max=pd.DataFrame(best),
        constant=pd.concat(simple, ignore_index=True),
    )


def exposures(lab, q):
    output = []
    pairs = []
    for start, mode in PERIODS:
        controls = {k: diagnostics(daily(q[k], start, mode)) for k in ("D2", S, "W", V)}
        for tag, item in q.items():
            a, (book, rule, k) = item
            f = daily(item, start, mode)
            summary = diagnostics(f)
            idx = np.flatnonzero(f.bought.to_numpy()) + lab.days.searchsorted(start) - 1
            actual = f.fraction.shift()[f.bought > 0]
            paid = (f.used / f.nav.shift())[f.bought > 0]
            output.append(
                dict(
                    tag=tag,
                    start=start,
                    mode=mode,
                    avg_factor=k[idx].mean(),
                    avg_budget=actual.mean(),
                    avg_paid=paid.mean(),
                    trades=len(idx),
                    cap=(actual >= 0.625 - 1e-12).sum(),
                    reduced=(actual < 0.32).sum(),
                    **summary,
                )
            )
            for base in ("D2", S, "W", V):
                for metric in ("mean", "vol"):
                    target = controls[base]
                    alt = equalize(a, f, k, rule, start, mode, target, metric)
                    if alt is None:
                        continue
                    pairs.append(
                        dict(
                            start=start,
                            mode=mode,
                            tag=tag,
                            base=base,
                            metric=metric,
                            relative=(1 + alt["gain"]) / (1 + target["gain"]) - 1,
                            **alt,
                        )
                    )
    return dict(exposure=pd.DataFrame(output), equal=pd.DataFrame(pairs))


def alignment(lab, q, index):
    """保持触发日和成交不变。把固定、D2 与 W 仓位强度的差别调平后再比较。"""
    records = []
    for tag in EDGE:
        r = decode(index[tag])
        same = lab.make(Rule(*r[:7], *D2[7:]))
        flat = fixed(lab, r, 1.0)
        w = lab.make(Rule(*r[:7], 10, 3.0, 0.75, 1.0))
        for start, mode in PERIODS:
            target = diagnostics(daily(same, start, mode))
            for label, item in (
                ("D2", same),
                ("flat", flat),
                ("W", w),
                ("own", q[tag]),
            ):
                a, (_, rule, k) = item
                f = daily(item, start, mode)
                z = diagnostics(f)
                for metric in ("mean", "vol"):
                    alt = equalize(a, f, k, rule, start, mode, target, metric)
                    assert alt is not None
                    records.append(
                        dict(
                            tag=tag,
                            size=label,
                            metric=metric,
                            start=start,
                            mode=mode,
                            before=z["gain"],
                            before_dd=z["dd"],
                            relative=(1 + alt["gain"]) / (1 + target["gain"]) - 1,
                            **alt,
                        )
                    )
    return pd.DataFrame(records)


def daily_exposure(f):
    """收盘按当日持股市值/净值计，所有空仓日在分母中。与按笔的实际花费区分。"""
    exposure = (f.nav - f.cash) / f.nav
    assert exposure.min() > -1.0e-10 and exposure.max() <= 1.0 + 1e-10
    return exposure.mean()


def daily_equal(lab, q):
    results = []
    for start, mode in PERIODS:
        targets = {base: daily(q[base], start, mode) for base in ("D2", V, S, "W")}
        for tag, item in q.items():
            a, (_, rule, k) = item
            f = daily(item, start, mode)
            norm = (
                f.nav.shift(1, fill_value=1.0).where(f.bought > 0).ffill().fillna(1.0)
            )
            live = (f.nav - f.cash).to_numpy() / norm.to_numpy()
            paid = (f.nav / norm - 1).to_numpy()

            def at(scale):
                return np.mean(scale * live / (1 + scale * paid))

            np.testing.assert_allclose(at(1.0), daily_exposure(f), atol=1.0e-12)
            for base, ref in targets.items():
                goal = daily_exposure(ref)
                lo = 0.0
                hi = 2.0 / k.max()
                if at(hi) < goal - 1e-10:
                    continue
                for _ in range(50):
                    mid = (lo + hi) * 0.5
                    if at(mid) < goal:
                        lo = mid
                    else:
                        hi = mid
                factor = hi
                alt = weighted(a, k * factor).frame(start, rule, mode)
                np.testing.assert_allclose(daily_exposure(alt), goal, atol=1.0e-10)
                np.testing.assert_array_equal(f.bought, alt.bought)
                results.append(
                    dict(
                        tag=tag,
                        start=start,
                        mode=mode,
                        base=base,
                        scale=factor,
                        actual=at(1.0),
                        goal=goal,
                        relative=alt.nav.iat[-1] / ref.nav.iat[-1] - 1,
                        **diagnostics(alt),
                    )
                )
    return pd.DataFrame(results)
