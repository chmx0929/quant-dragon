"""组合择时跨期验证。对照独有信号、过去合格首名、固定配比、各自单仓和重分配前后的净值。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import metrics, reserve
from research.multi_v4_20261220.rules import SCENES

from . import allocation_check as ac
from . import basis as b
from . import catalog as cat
from . import (
    defense,
    defense_report,
    frequency,
    inference,
    multiple,
    reports,
    risk,
    separate,
    suite,
    traces,
)
from . import portfolio as po
from . import rotation as rt


def load(a, f, q, opts):
    data, names = defense.reduce(a, q, defense.flags(a)["H60"])
    pool = dict(opts)
    pool.update(defense.options(names, suite.table("defense_choices", "defensive")))
    pool.update(defense_report.alternatives(q))
    return data, pool


def define(raw, a, f):
    methods = rt.choices(raw["rot_choices"])
    for k in frequency.BASE:
        methods["Four_" + k] = {
            0: (k, "range_4", 0.5, -0.25 if k in ("Kpair", "H_Kpair") else 0.25)
        }
    t = frequency.extend(a, f, raw["freq_picks"], methods)
    return methods, t


def parameters(methods):
    rows = []
    for tag, values in methods.items():
        for d, choice in sorted(values.items()):
            pair, feature, center, step = choice
            rows.append(
                dict(
                    tag=tag,
                    effective=d,
                    pair=pair,
                    indicator=feature,
                    center=center,
                    step=step,
                )
            )
    return pd.DataFrame(rows)


def shifts(a, t, g, label, d):
    trades = d["deals"].copy()
    dates = trades.signal
    location = a.tape.day.searchsorted(dates.to_numpy())
    for count in (4, 5):
        trades["recent" + str(count)] = [
            int((a.tape.code[max(0, i - count) : i] >= 0).sum()) for i in location
        ]
    # 资金复位后有一笔成交时，按成交日的期初份额核算。持仓中不改变两侧单位数。
    rows = g.index.searchsorted(trades.buy)
    trades["planned"] = g.target.iloc[rows - 1].to_numpy()
    trades["reset"] = g.reset.iloc[rows].to_numpy()
    trades["left"] = np.where(
        trades.reset > 0, trades.planned, g.left_fraction.iloc[rows - 1].to_numpy()
    )
    trades["fraction"] = trades.cost / g.nav.iloc[rows - 1].to_numpy()
    trades["tag"] = label
    assert np.max(np.abs(trades.left - trades.planned)[trades.reset > 0]) < 1e-11
    return trades


def uncertainty(paths, original):
    common = list(paths)
    curves = {k: multiple.collect(g.index, g.nav.to_numpy()) for k, g in paths.items()}
    ordered = np.stack([inference.budget(g) for g in paths.values()])
    rows = []
    for size in (1, 3, 6):
        v = inference.draw(ordered, inference.index(ordered.shape[1], size))
        for i, k in enumerate(common):
            if k not in ac.WATCH:
                continue
            for ref in ac.REFS:
                delta = v[i] - v[common.index(ref)]
                rows.append(
                    dict(
                        tag=k,
                        block=size,
                        reference=ref,
                        gain_up=(delta[:, 0] > 1.0e-10).mean(),
                        win_up=(delta[:, 2] > 1.0e-10).mean(),
                        lower=(delta[:, 1] < -1.0e-10).mean(),
                        sharpe_up=(delta[:, 3] > 1.0e-10).mean(),
                        **inference.metrics(delta),
                    )
                )
    return curves, pd.DataFrame(rows)


def activation(a, t, opts, methods):
    rows = []
    starts = a.tape.day
    sample = starts[np.r_[True, (starts // 100)[1:] != (starts // 100)[:-1]]]
    sample = sorted(set([b.G, *sample[sample >= b.MAIN]]))
    for tag in (
        "Four_Kpair",
        "Four_H_Kpair",
        "Four_GK",
        "Four_H_G50",
        "F_GK",
        "R_diverse",
        "R_walk_fixed",
        "R_walk_absolute",
        "F_H_mix",
    ):
        series = methods[tag]
        for d in sample:
            if d < min(series) or len(starts) - starts.searchsorted(d) < 242:
                continue
            for mode in ("matched", "joint") if d >= b.G else ("matched",):
                g, v, _ = rt.view(a, t, opts, series, d, mode)
                rows.append(
                    dict(
                        tag=tag,
                        origin=d,
                        mode=mode,
                        **dict(zip(po.FIELDS, v, strict=True)),
                    )
                )
    return pd.DataFrame(rows)


def run(a, f, q, opts):
    q, opts = cat.extend(q, opts, f)
    a, opts = load(a, f, q, opts)
    data = rt.search(a, f, q, opts)
    data.update(frequency.search(a, f, q, opts))
    methods, t = define(data, a, f)
    data["rot_policy"] = parameters(methods)
    data["decomposition"] = ac.decomposition(a, q, opts)
    early, ef = b.rebuild(True)
    early, _ = separate.shapes(early, ef, q)
    old, _ = defense.reduce(early, q, defense.flags(early, True)["H60"])
    features = frequency.extend(old, ef, data["freq_picks"], {})
    annual = []
    equal = []
    logs = []
    insight = []
    record = []
    daily = []
    paths = {k: reports.view(a, q, opts, k)[0] for k in ac.REFS}
    for tag, series in methods.items():
        origins = (
            (b.G, b.R, b.MAIN, 20170101, 20110101)
            if tag in ac.WATCH
            else (b.G, b.R, b.MAIN)
        )
        for start in origins:
            if start < min(series):
                continue
            signal, frame = (old, features) if start == 20110101 else (a, t)
            for mode in (
                SCENES
                if start == b.G and tag in ac.WATCH
                else (*rt.MODES, "joint")
                if start == b.G
                else ("matched", "direct")
            ):
                g, res, c = rt.view(signal, frame, opts, series, start, mode)
                years = metrics.years(g)
                np.testing.assert_allclose(
                    res, [years[0][k] for k in po.FIELDS], atol=1e-10
                )
                annual.extend(
                    dict(tag=tag, origin=start, mode=mode, **x) for x in years
                )
                if tag in ac.WATCH and mode in ("matched", "joint") and start == b.G:
                    _, e, d = ac.proof(a, t, opts, series, start, mode)
                    record.append(
                        dict(
                            tag=tag,
                            mode=mode,
                            error=e.gap,
                            resets=g.reset.sum(),
                            days=len(g),
                        )
                    )
                    if mode == "matched":
                        paths[tag] = g
                        logs.append(shifts(a, t, g, tag, d))
                        insight.append(dict(tag=tag, **traces.stats(a, g, d, e)))
                        cols = reports.DAILY + [
                            "target",
                            "reset",
                            "left_fraction",
                            "left_orders",
                            "right_orders",
                            "left_bought",
                            "right_bought",
                        ]
                        daily.append(g[cols].assign(tag=tag).reset_index())
                    for method in ("sameVol", "sameGross", "prior"):
                        if method == "prior":
                            scaled = reserve.intervals(g, 0.15, 242)
                        else:
                            _, scaled = risk.scale(
                                g,
                                "vol" if method == "sameVol" else "gross",
                                0.15 if method == "sameVol" else 0.14,
                            )
                        equal.append(
                            dict(
                                tag=tag,
                                mode=mode,
                                method=method,
                                **metrics.measure(risk.rewrite(g, scaled)),
                            )
                        )
    data.update(
        rot_annual=pd.DataFrame(annual),
        rot_equal=pd.DataFrame(equal),
        rot_ledger=pd.concat(daily, ignore_index=True),
        rot_checks=pd.DataFrame(record),
        rot_deals=pd.concat(logs, ignore_index=True),
        rot_diagnostics=pd.DataFrame(insight),
    )
    print("择时检验，重新触发共同中断与删单。", flush=True)
    olddeals = pd.concat(
        (suite.table("deals", "accounts"), suite.table("high_deals", "defensive")),
        ignore_index=True,
    )
    trades = pd.concat(
        [olddeals[olddeals.tag.isin(ac.REFS)], data["rot_deals"]], ignore_index=True
    )
    assert set(trades.tag) == set(ac.REFS) | set(ac.WATCH)
    data.update(ac.tests(a, t, q, opts, methods, trades))
    data["rot_starts"] = activation(a, t, opts, methods)
    curves, data["rot_boot"] = uncertainty(paths, f)
    data["rot_multiple"], data["rot_max"] = frequency.corrected(
        a, f, opts, curves, suite.table("maxima", "inference")
    )
    return data, {
        "freq_all",
        "rot_sources",
        "rot_remove",
        "rot_ledger",
        "rot_max",
        "rot_starts",
        "rot_boot",
    }
