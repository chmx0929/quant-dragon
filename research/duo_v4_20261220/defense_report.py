"""在高板对照上核算减半造成的真实资金差异，并与去掉相同机制的结果对应。"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import audit, metrics, reserve
from research.multi_v4_20261220.rules import SCENES

from . import basis as b
from . import catalog as cat
from . import defense as df
from . import failures, inference, reports, reprice, risk, suite, traces
from . import portfolio as po

WATCH = (
    "H_G50",
    "H_G30",
    "H_G40",
    "H_WK",
    "H_Kpair",
    "H_GW30",
    "H_mix",
    "H_WKs",
    "H_reg_sharpe",
    "H_reg_opposed",
    "H_reg_stable",
    "H_minimum_funded",
    "H_minimum_cut_only",
    "H_roll_funded",
    "H_roll_opposed",
    "G_K30W",
    "G_K15W",
)
KEYS = ("H_G30", "H_G50", "H_mix", "H_GW30", "H_Kpair", "H_WKs", "G_K30W", "G_K15W")
BASIC = ("G30", "GK", "Kpair", "WK", "W", "K", "Original", "v4", "K15W")


def alternatives(q):
    return {
        "G_K30W": b.Pair(q["G"], q["K30W"], 0.30),
        "G_K15W": b.Pair(q["G"], q["K15W"], 0.30),
        "G_W30": b.Pair(q["G"], q["W"], 0.30),
        "G40": b.Pair(q["G"], q["K"], 0.40),
    }


def compare(a, q, masks):
    rows = []
    actual = []
    for label, v in masks.items():
        data, names = df.reduce(a, q, v)
        pairs = df.simple(names)
        for tag, p in pairs.items():
            for origin in (b.MAIN, b.G, b.R, 20170101):
                modes = (
                    ("matched", "joint", "direct", "five", "late")
                    if origin == b.G
                    else ("matched", "direct")
                )
                for m in modes:
                    g, z, c = po.view(data.tape, p, origin, m)
                    dates = g.index[:-1]
                    flag = v[data.tape.day.searchsorted(dates)]
                    both = (g.right_bought > 0).to_numpy()[1:]
                    rows.append(
                        dict(
                            tag=tag,
                            origin=origin,
                            mode=m,
                            cut=label,
                            hits=int((flag & both).sum()),
                            announced=int(
                                (flag & (g.right_orders.to_numpy()[:-1] > 0)).sum()
                            ),
                            **z,
                        )
                    )
        if label in ("H60", "M60"):
            for name in df.SOURCE:
                for origin in (b.G, b.MAIN, b.R, 20170101):
                    _, x, _ = audit.verify(data, names["H" + name], origin)
                    _, y, _ = audit.verify(a, q[name], origin)
                    r = x["trades"].merge(
                        y["trades"],
                        on=["signal", "buy", "sell", "symbol", "name"],
                        suffixes=("_cut", "_base"),
                        validate="1:1",
                    )
                    assert len(r) == len(x["trades"]) == len(y["trades"])
                    take = v[a.tape.day.searchsorted(r.signal)]
                    np.testing.assert_array_equal(
                        r.portion_cut < r.portion_base - 1.0e-10, take
                    )
                    np.testing.assert_allclose(r.stock_cut, r.stock_base, atol=1e-10)
                    for idx in r[take].itertuples():
                        actual.append(
                            dict(
                                tag=name,
                                origin=origin,
                                cut=label,
                                signal=idx.signal,
                                symbol=idx.symbol,
                                name=idx.name,
                                buy=idx.buy,
                                sell=idx.sell,
                                portion=idx.portion_base,
                                reduced=idx.portion_cut,
                                stock=idx.stock_base,
                                log_effect=idx.log_cut - idx.log_base,
                            )
                        )
    return pd.DataFrame(rows), pd.DataFrame(actual)


def allocations(a, q):
    rows = []
    for tag, p in {**df.simple(q), **alternatives(q)}.items():
        if tag not in (
            "H_G50",
            "H_GW30",
            "H_mix",
            "H_Kpair",
            "H_WK",
            "G_K30W",
            "G_K15W",
        ):
            continue
        for origin, mode in (
            (b.G, "matched"),
            (b.G, "joint"),
            (b.MAIN, "matched"),
            (b.R, "matched"),
        ):
            for share in np.arange(1, 20) / 20:
                g, z, n = po.view(a.tape, replace(p, share=float(share)), origin, mode)
                _, v = risk.scale(g, "vol", 0.15)
                rows.append(
                    dict(
                        tag=tag,
                        origin=origin,
                        mode=mode,
                        share=share,
                        normal_gain=v[-1, 0] - 1,
                        **z,
                    )
                )
    return pd.DataFrame(rows)


def run(a, f, q, opts):
    q, opts = cat.extend(q, opts, f)
    masks = df.flags(a)
    d, params = df.reduce(a, q, masks["H60"])
    print("复核高板状态和目标配比。", flush=True)
    picks, log = df.search(d, params)
    allp = {**df.options(params, picks), **alternatives(params)}
    params_out = []
    for tag, p in allp.items():
        for when in sorted(p.left) if isinstance(p.left, dict) else [0]:
            z = p.share[when] if when else p.share
            for j, v in enumerate((p.left, p.right)):
                r = v[when] if when else v
                base = {params["H" + m].weight: params[m].weight for m in df.SOURCE}
                params_out.append(
                    dict(
                        tag=tag,
                        effective=when,
                        arm=j,
                        part=z if j == 0 else 1.0 - z,
                        high_guard=r.weight in base,
                        source=base.get(r.weight, r.weight),
                        **r._asdict(),
                    )
                )
    alt, orders = compare(a, q, masks)
    data = dict(
        defense_choices=picks,
        defense_grid=log,
        defense_policy=pd.DataFrame(params_out),
        high_trials=alt,
        high_actual=orders,
        high_curve=allocations(d, params),
        high_flags=pd.DataFrame({"day": a.tape.day, **masks}),
    )
    early, ff = b.rebuild(True)
    from . import separate

    early, _ = separate.shapes(early, ff, q)
    old, _ = df.reduce(early, q, df.flags(early, True)["H60"])
    annual = []
    standard = []
    val = []
    deals = []
    details = []
    ledger = []
    paths = {}
    for tag, p in allp.items():
        for start in (b.G, b.MAIN, b.R, 20170101, 20110101):
            if isinstance(p.left, dict) and start < b.G:
                continue
            source = old if start == 20110101 else d
            modes = (
                SCENES
                if start == b.G and tag in WATCH
                else df.CASES
                if start == b.G
                else ("matched", "direct")
            )
            for mode in modes:
                g, z, n = po.view(source.tape, p, start, mode)
                annual.extend(
                    dict(tag=tag, origin=start, mode=mode, **v)
                    for v in metrics.years(g)
                )
                if tag in WATCH and start == b.G and mode in ("matched", "joint"):
                    e = traces.proof(source, (p.left, p.right), start, mode)
                    parts = traces.merge(e, g, p)
                    val.append(dict(tag=tag, mode=mode, gap=e.gap, rows=len(g)))
                    if mode == "matched":
                        paths[tag] = g
                        deals.append(parts["deals"].assign(tag=tag))
                        details.append(
                            dict(tag=tag, **traces.stats(source, g, parts, e))
                        )
                        ledger.append(g[reports.DAILY].assign(tag=tag).reset_index())
                    for method in ("sameVol", "sameGross", "prior"):
                        if method == "prior":
                            scaled = reserve.intervals(g, 0.15, 242)
                        else:
                            _, scaled = risk.scale(
                                g,
                                "vol" if method == "sameVol" else "gross",
                                0.15 if method == "sameVol" else 0.14,
                            )
                        standard.append(
                            dict(
                                tag=tag,
                                mode=mode,
                                method=method,
                                **metrics.measure(risk.rewrite(g, scaled)),
                            )
                        )
    data.update(
        high_annual=pd.DataFrame(annual),
        high_risk=pd.DataFrame(standard),
        high_checks=pd.DataFrame(val),
        high_deals=pd.concat(deals, ignore_index=True),
        high_diagnostics=pd.DataFrame(details),
        high_ledger=pd.concat(ledger, ignore_index=True),
    )
    active = {**opts, **allp}
    prior = suite.table("deals", "accounts")
    combined = pd.concat(
        [prior[prior.tag.isin(BASIC)], data["high_deals"]], ignore_index=True
    )
    assert set(BASIC) | set(WATCH) == set(combined.tag)
    print("防守对照漏买与月份重采样。", flush=True)
    with patch.object(failures, "TRIAL", (*BASIC, *WATCH)):
        evidence = failures.dependence(d, q, active, combined)
        data.update({"high_" + k: v for k, v in evidence.items()})
    test = []
    for kind, events, days in failures.opportunity(d.tape, "matched"):
        if kind not in ("two", "miss5", "miss10", "buy"):
            continue
        for tag in WATCH:
            v = failures.scenario(d, q, active, tag, events)
            worst = v[:, 1].argmax()
            test.append(
                dict(
                    first=d.tape.day[days[worst, 0]] if days[worst, 0] else 0,
                    second=d.tape.day[days[worst, 1]] if days[worst, 1] else 0,
                    **failures.quant(tag, "matched", kind, v),
                )
            )
    data["high_fail"] = pd.DataFrame(test)
    augmented = {**paths, **{tag: reports.view(d, q, opts, tag)[0] for tag in BASIC}}
    v = np.stack([inference.budget(g) for g in augmented.values()])
    draw = inference.draw(v, inference.index(v.shape[1], 3))
    record = []
    for i, tag in enumerate(augmented):
        if tag not in WATCH:
            continue
        for ref in BASIC:
            delta = draw[i] - draw[list(augmented).index(ref)]
            record.append(
                dict(
                    tag=tag,
                    reference=ref,
                    gain_up=(delta[:, 0] > 1.0e-10).mean(),
                    sharpe_up=(delta[:, 3] > 1.0e-10).mean(),
                    lower=(delta[:, 1] < -1.0e-10).mean(),
                    **inference.metrics(delta),
                )
            )
    data["high_boot"] = pd.DataFrame(record)
    with patch.object(reprice, "NAMES", KEYS):
        data.update({"high_" + k: v for k, v in reprice.perturb(d, active).items()})
    restricted = {
        **{k: opts[k] for k in BASIC if k in opts},
        **{k: active[k] for k in WATCH},
    }
    from . import stress

    with patch.object(failures, "TRIAL", (*BASIC, *WATCH)):
        data["high_starts"] = stress.monthly(d, q, restricted)
    return data, {
        "high_trials",
        "high_gap",
        "high_sources",
        "high_ledger",
        "high_neighbors",
        "high_starts",
        "high_flags",
    }
