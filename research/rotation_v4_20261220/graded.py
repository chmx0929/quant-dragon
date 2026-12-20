"""仅验证资金网格内的渐变版本。调拨固定在信号日，报价、两个账户的成交都仍按原时序。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

import numpy as np
import pandas as pd

from research.exit_v4_20261220 import accounts

from . import (
    capital,
    catalog,
    challenge,
    correction,
    effects,
    evidence,
    history,
    inputs,
    integrity,
    ledger,
    oracle,
    resample,
    storage,
    stress,
    uncertainty,
)
from . import engine as e
from . import (
    population as pop,
)
from . import rules as r

NAMES = {
    "C25": ("H10", capital.SMOOTH),
    "L35": ("H10", (1, 40, 35)),
    "L30": ("H10", (1, 40, 30)),
    "L35_hold": ("H0", (1, 40, 35)),
    "L35_part": ("T30", (1, 40, 35)),
    "L35_U": ("U80", (1, 40, 35)),
}


def source():
    return {**catalog.from_archive(("H0", "H10")), **challenge.focus()}


def models(data):
    p = source()
    return {
        k: capital.daily(data, p[t], capital.funds(data, [f])[0])
        for k, (t, f) in NAMES.items()
    }


def weights(data):
    sets = [n[1] for n in NAMES.values()]
    f = capital.funds(data, sets)
    w = pd.DataFrame(f.T, columns=NAMES).assign(day=data.days)
    for j in range(data.lo() + 1, len(data.days) + 1):
        cut = replace(data, feed=inputs.short(data.feed, j))
        np.testing.assert_array_equal(capital.funds(cut, sets), f[:, :j])
    return w


def transfers(data, programs):
    bases = source()
    gaps = []
    changes = []
    episodes = []
    for k, schedule in programs.items():
        t, config = NAMES[k]
        base = bases[t]
        result = e.run(data, schedule)
        raw = e.run(data, base)
        diff = effects.attr(data, result) - effects.attr(data, raw)
        before = raw[1]
        current = result[1]
        for col in ["reset", "held", "buys", "plan", "n", "swap_buys", "extensions"]:
            np.testing.assert_array_equal(current[col], before[col])
        for i in np.flatnonzero(current.reset.to_numpy() > 0):
            ix = data.lo() + i
            if abs(current.left_w.iloc[i] - before.left_w.iloc[i]) < 1e-9:
                continue
            alt = schedule.copy()
            alt[int(data.days[ix])] = base
            if ix + 1 < len(data.days):
                alt[int(data.days[ix + 1])] = schedule[
                    max(x for x in schedule if x <= data.days[ix + 1])
                ]
            z = e.run(data, alt)
            spread = effects.attr(data, result) - effects.attr(data, z)
            info = dict(
                tag=k,
                reference=t,
                signal=data.days[ix],
                symbol=data.names[data.t.code[ix]],
                market=data.feed.m[ix, 1] * 100,
                prior=before.left_w.iloc[i],
                now=current.left_w.iloc[i],
            )
            gaps.append(
                dict(
                    **info,
                    log=spread.sum(),
                    direct=spread[ix].sum(),
                    future=spread[ix + 1 :].sum(),
                    gain=z[0].gain,
                    dd=z[0].dd,
                    sharpe=z[0].sharpe,
                )
            )
            for other in np.flatnonzero(np.abs(spread.sum(1)) > 1e-10):
                episodes.append(
                    dict(
                        **info,
                        moved=data.days[other],
                        asset=data.names[data.t.code[other]],
                        growth=spread[other].sum(),
                    )
                )
        np.testing.assert_allclose(
            diff.sum(), sum(q["log"] for q in gaps if q["tag"] == k), atol=1e-8
        )
        for delta in (-10, -5, -1, 0, 1, 5, 10):
            alloc = capital.funds(data, [config], delta)
            z, g = capital.band(data, base, alloc, inputs.FIRST, "matched")
            if not delta:
                np.testing.assert_allclose(z[0], result[0].to_numpy(), atol=1e-10)
            changes.append(
                dict(tag=k, delta=delta, **dict(zip(e.FIELDS, z[0], strict=True)))
            )
    return dict(
        transfer=pd.DataFrame(gaps),
        episodes=pd.DataFrame(episodes),
        changes=pd.DataFrame(changes),
    )


def corrected(data, programs):
    labels, q, _, dates, ix = pop.contrib(data)
    mats = []
    for k, p in programs.items():
        s, g, *_ = e.run(data, p)
        path = (g.nav / g.nav.shift(fill_value=1.0) - 1.0).to_numpy()[None, :]
        mats.append(pop.columns(path, ix, np.array([s.vol]))[:, 0])
    merged = np.concatenate([q, np.stack(mats, axis=1)], axis=1)
    names = list(labels) + list(programs)
    levels = (
        storage.get("capital", "envelope")[["log", "log_unit", "sr", "sr_unit"]]
        .to_numpy()
        .T.reshape(2, 2, -1)
        .copy(order="C")
    )
    # 补入两个参照，全部新位置已在资金网格内，不再增加试验计数。
    for k in ("U80_hold", "U80_serial"):
        s, g, *_ = e.run(data, source()[k])
        path = (g.nav / g.nav.shift(fill_value=1.0) - 1.0).to_numpy()[None, :]
        merged = np.concatenate(
            [merged, pop.columns(path, ix, np.array([s.vol]))], axis=1
        )
        names.append(k)
    return pd.DataFrame(
        correction.family(names, merged, levels, targets=list(programs))
    )


def outages(data, programs):
    rng = np.random.default_rng(uncertainty.SEED + 1)
    days = len(data.days) - data.lo()
    mask = rng.random((uncertainty.N, days)) < 0.10
    commands = uncertainty.interruption(mask, data.lo(), "both")
    samples = {}
    stats = []
    from . import batch

    for k, v in {**r.OLD, **catalog.from_archive(("H10", "H0")), **programs}.items():
        val = batch.shocks(data, v, commands).to_numpy()
        samples[k] = val
        stats.extend(uncertainty.note(val, None, {}, k))
        if k in programs:
            for a in (*r.OLD, "H0", "H10"):
                stats.extend(uncertainty.note(val, samples[a], {}, k, a))
    df = pd.DataFrame(stats)
    prior = storage.get("uncertainty", "reject")
    old = prior[
        (prior.span == 1)
        & (prior.kind == "both")
        & (prior.rate == 10)
        & (prior["mode"] == "matched")
        & prior.reference.isna()
    ]
    match = df[~df.tag.isin(programs)].fillna(0)
    np.testing.assert_allclose(
        old.set_index(["tag", "metric"]).loc[
            match.set_index(["tag", "metric"]).index, "median"
        ],
        match["median"],
        atol=1e-9,
    )
    return df


def run(data, raw):
    programs = models(data)
    models0 = {**r.OLD, **catalog.from_archive(("H10", "H0")), **programs}
    schema = weights(data)
    records = defaultdict(list)
    risk = []
    metrics = []
    books = []
    intraday = []
    prefix = []
    annual = []
    for k, p in programs.items():
        for mode in ("matched", "joint_late", "joint", "direct"):
            s, g, detail = ledger.details(data, p, raw, mode=mode)
            risk.extend(
                dict(tag=k, mode=mode, **v) for v in accounts.risk(g, verify=True)
            )
            if mode not in ("matched", "joint_late"):
                continue
            books.append(
                dict(tag=k, mode=mode, **oracle.verify(data, p, raw, mode=mode))
            )
            prefix.append(dict(tag=k, mode=mode, **integrity.prefix(data, p, mode)))
            metrics.append(dict(tag=k, mode=mode, **evidence.activity(g, detail)))
            intraday.append(
                dict(tag=k, mode=mode, **ledger.intraday(data, raw, g, detail))
            )
            if mode == "matched":
                annual.extend(ledger.annual(k, g))
            for n, v in dict(
                **detail,
                switches=evidence.swaps(data, g, detail),
                age_profile=evidence.by_age(detail),
            ).items():
                if len(v):
                    records[n].append(v.assign(tag=k, mode=mode))
        print("渐变逐账", k, flush=True)
    details = {
        key: pd.concat(tables, ignore_index=True) for key, tables in records.items()
    }
    scenarios = stress.run_modes(data, models0)
    scenarios = scenarios[scenarios.tag.isin(programs)].reset_index(drop=True)
    check = storage.get("capital", "grid")
    for k, (t, (view, width, power)) in NAMES.items():
        path = check[
            (check.tag == t)
            & (check.view == view)
            & (check.width == width)
            & (check.power == power)
            & (check.origin == inputs.FIRST)
        ].set_index("mode")
        target = scenarios[scenarios.tag == k].set_index("mode").loc[path.index]
        np.testing.assert_allclose(path[e.FIELDS], target[e.FIELDS], atol=1e-9)
    return dict(
        **details,
        annual=pd.DataFrame(annual),
        activity=pd.DataFrame(metrics),
        intraday=pd.DataFrame(intraday),
        risk=pd.DataFrame(risk),
        proof=pd.DataFrame(books),
        prefix=pd.DataFrame(prefix),
        weights=schema,
        scenarios=scenarios,
        probabilities=corrected(data, programs),
        reject=outages(data, programs),
        **transfers(data, programs),
        **history.months(data, models0),
        **resample.blocks(data, models0),
        single=pd.concat(
            [stress.single(data, p, k) for k, p in programs.items()], ignore_index=True
        ),
        omit=stress.omit(data, programs),
        common=effects.common(data, programs),
        cluster=effects.combined(data, programs),
    )
