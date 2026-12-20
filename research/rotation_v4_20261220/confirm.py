"""收敛参数的全量配对复核。在相同价格、寿命与资金背景比较质量门、保护和整笔或动态分批。"""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd

from . import batch, blocked, catalog, grid, tiers
from . import engine as e
from . import matched as ma
from . import rules as r
from .inputs import FIRST, check

DYNAMIC = ("T30", "T_weak", "T_spread", "T_mkt", "T_q", "T_bill", "T_peak", "T_cash")
KEYS = (
    "U",
    "U80",
    "U80_hold",
    "U80_serial",
    "U80_half",
    "U75",
    "T30",
    "T_cash",
    "H80",
    "Hq",
    "P95",
    "Fixed67",
    "H_bridge",
)
REPORT = (
    *catalog.OLD,
    "H10",
    "H0",
    "H75",
    "T30",
    "U",
    "U80",
    "U80_hold",
    "T_cash",
    "H80",
    "H_bridge",
    "P95",
    "Fixed67",
)
SAMPLE = ("T30", "U", "U80", "U80_hold", "T_cash", "H80", "H_bridge", "P95", "Fixed67")
MIX = ("H10", "cap", "shape", "q", "U", "renew", "piece", "staged", "stagedU")
FUNDS = (
    r.Funds(),
    r.KK,
    ma.METHODS[2],
    ma.METHODS[3],
    r.Funds(8, 20, 80, 10),
    r.Funds(8, 35, 65, 10),
    r.Funds(8, 15, 85, 10),
    r.Funds(8, 5, 95, 10),
)
GROUPS = ("rule", "price", "time", "weight")


def build(family, money=2, span=0, **kw):
    w = FUNDS[money]
    if span:
        w = w._replace(span=span)
    options = {}
    if family in ("q", "U", "stagedU", "renew", "piece"):
        options.update(quality=7, hurdle=20, strong=0)
    if family in ("U", "stagedU", "renew", "piece"):
        options.update(s_lead=50)
    if family == "cap":
        options.update(cap=75)
    if family == "shape":
        options.update(hold=3, edge=20, strong=30)
    if family in ("staged", "stagedU"):
        options.update(style=12, share=50, weak=30)
    if family == "piece":
        options.update(share=50)
    options.update(kw)
    return replace(ma.h("extend" if family == "renew" else "both", **options), funds=w)


def models():
    q = blocked.reduced()
    models = {
        "U": build("U"),
        "U80": build("U", 4),
        "U80_hold": build("renew", 4),
        "U80_serial": build("U", 4, feasible=0, parallel=0),
        "U80_half": build("piece", 4),
        "U75": build("U", 4, cap=75),
        "U_staged": build("stagedU", 4),
        "U_no_guard": build("U", 4, protect=0),
        "U_no_renew": build("U", 4, extra=0),
        "U_only": build("U", 4, feasible=2),
        "U_hold": build("renew"),
        "U80_strong": build("U", 4, strong=15),
        "U80_low": build("U", 4, hurdle=0),
        "U80_high": build("U", 4, hurdle=40),
        "Hq": build("q"),
        "Hq80": build("q", 4),
        "H80": build("H10", 4),
        "H_simple": build("shape"),
        "H_same": build("H10", s_lead=50),
        "H_bridge": q["H10_fast_9"],
        "H_bridge_both": q["H10_both_9"],
        "H_bridge_slow": q["H10_slow_9"],
        "H0_bridge": q["H0_fast_9"],
        "T30": tiers.setting("KK4", 9),
        "T_weak": tiers.setting("KK4", 4),
        "T_zero": tiers.setting("KK4", 5),
        "T_spread": tiers.setting("KK4", 14),
        "T_mkt": tiers.setting("KK4", 20),
        "T_q": tiers.recover("KK4", "tiers", 36945),
        "T_bill": tiers.recover("KK4", "entry", 73851),
        "T_peak": tiers.recover("KK4", "entry", 74106),
        "T_cash": tiers.recover("KK4", "cash", 51620),
        "T_hold": tiers.recover("KK4", "holding", 111096),
        "T_early": tiers.recover("KK4", "tiers", 19772),
        "Fixed67": ma.recover("KK4", "timing", 458902),
        "Fixed67_2": ma.recover("KK4", "timing", 458900),
        "P95": build("H10", 7),
        "Peak_br": ma.recover("KK4", "threshold", 36228),
    }
    assert set(KEYS) <= set(models)
    assert models["T30"] == build("staged")
    return models


def axes(group):
    if group == "rule":
        return dict(
            family=("H10", "U", "staged", "stagedU"),
            money=(0, 1, 2, 3, 4),
            hurdle=(0, 10, 15, 20, 25, 30, 40),
            edge=(20, 30, 40, 50, 60),
            strong=(0, 15, 30),
            surround=(-20, -10, 0),
            protect=(0, 150, 200, 250),
            cap=(75, 100),
        )
    if group == "time":
        return dict(
            family=MIX,
            money=(2, 3, 4),
            life=(3, 4, 5),
            extra=(2, 3, 4, 5),
            life_b=(2, 3, 4),
            s_life=(6, 7, 8),
            s_life_b=(3, 4, 5),
            trail=(1, 2, 3),
            s_trail=(1, 2, 3),
        )
    if group == "price":
        return dict(
            family=("H10", "q", "renew", "staged", "stagedU"),
            money=(2, 4),
            lead=(40, 45, 50, 55, 60),
            s_lead=(40, 45, 50, 55, 60, 65),
            br=(0, 10, 20, 30, 50),
            s_br=(0, 10, 20, 30),
            bid_adj=(0, 25, 50, 75),
            lift=(0, 25, 40, 50),
            s_lift=(0, 25, 40, 50),
        )
    if group == "weight":
        return dict(
            family=MIX, span=range(1, 21), a=range(5, 100, 5), b=range(5, 100, 5)
        )
    raise KeyError(group)


def policy(group, values):
    if group == "weight":
        return replace(
            build(values["family"]),
            funds=r.Funds(8, values["a"], values["b"], values["span"]),
        )
    if group == "price":
        if values["lift"] == 0:
            values["wait"] = 0
        if values["s_lift"] == 0:
            values["s_wait"] = 0
    return build(**values)


def recover(group, idx):
    a = axes(group)
    ix = np.unravel_index(idx, tuple(map(len, a.values())))
    return policy(group, {k: v[j] for j, (k, v) in zip(ix, a.items(), strict=True)})


def setup(group):
    a = axes(group)
    jobs = np.empty((int(np.prod(list(map(len, a.values())))), 3), np.int32)
    sides = {}
    funds = {}
    for j, vec in enumerate(product(*a.values())):
        p = policy(group, dict(zip(a, vec, strict=True)))
        jobs[j] = (
            sides.setdefault(p.left, len(sides)),
            sides.setdefault(p.right, len(sides)),
            funds.setdefault(p.funds, len(funds)),
        )
    return np.array(list(sides), np.int32), np.array(list(funds), np.int32), jobs


def decide(data, group):
    args = setup(group)
    z, ok, score, scenes, x = grid.robust(data, FIRST, args, "KK4", details=True)
    a = axes(group)
    index = np.arange(len(z)).reshape(len(a["family"]), -1)
    minimum = np.min([v[:, 0] for v in x], axis=0)
    maximum = np.max([v[:, 1] for v in x], axis=0)
    summary = []
    peaks = []
    effects = []
    funds = []
    rules, fractions, keys = args
    allowed = (fractions[keys[:, 2], 1:3].min(axis=1) >= 20) & (
        fractions[keys[:, 2], 1:3].max(axis=1) <= 80
    )
    ref = batch.frame(data, {**r.OLD, "H10": ma.h()})
    cube = np.column_stack([z[:, [0, 1, 2, 4]], x[-1][:, [0, 1]], score])
    for j, family in enumerate(a["family"]):
        full = index[j]
        for key, mask in (
            ("any", ok),
            ("center", ok & allowed & grid.okclean(z)),
            (
                "active",
                ok & allowed & grid.okclean(z) & (z[:, 14] >= 3) & (z[:, 16] >= 2),
            ),
        ):
            ids = full[mask[full]]
            if not len(ids):
                continue
            head = dict(group=group, family=family, kind=key)
            summary.append(
                dict(
                    **head,
                    n=len(ids),
                    gain=np.median(z[ids, 0]),
                    dd=np.median(z[ids, 1]),
                    sharpe=np.median(z[ids, 4]),
                    stress=np.median(x[-1][ids, 0]),
                    **{
                        "beat_" + k: grid.beat(z[ids], row.to_numpy()).sum()
                        for k, row in ref.iterrows()
                    },
                )
            )
            for name, values in (
                ("score", score),
                ("gain", z[:, 0]),
                ("sr", z[:, 4]),
                ("floor", minimum),
                ("stress", scenes[-1]),
            ):
                i = ids[np.argmax(values[ids])]
                peaks.append(
                    dict(
                        **head,
                        how=name,
                        idx=i,
                        score=score[i],
                        floor=minimum[i],
                        max_dd=maximum[i],
                        **dict(zip(e.FIELDS, z[i], strict=True)),
                    )
                )
        if group == "weight":
            for i in full:
                m, first, last, span = fractions[keys[i, 2]]
                if first + last == 100 and first <= 50:
                    funds.append(
                        dict(
                            family=family,
                            a=first,
                            b=last,
                            span=span,
                            gain=z[i, 0],
                            dd=z[i, 1],
                            sr=z[i, 4],
                            vol=z[i, 5],
                            win=z[i, 2],
                            min_gain=minimum[i],
                            max_dd=maximum[i],
                            stress=x[-1][i, 0],
                        )
                    )
        for ref0 in ("H10", "q", "U", "renew"):
            if ref0 not in a["family"] or family == ref0:
                continue
            base = index[a["family"].index(ref0)]
            diff = ma.effects(
                cube[full],
                cube[base],
                ("gain", "dd", "win", "sharpe", "stress", "stress_dd", "score"),
            )
            effects.append(dict(group=group, family=family, against=ref0, **diff))
    digest = sha256(
        np.round(np.column_stack([z, score, scenes.T]), 10).astype("<f8").tobytes()
    ).hexdigest()
    return (
        peaks,
        summary,
        effects,
        funds,
        [dict(group=group, positions=len(z), eligible=ok.sum(), digest=digest)],
    )


def run(data):
    check()
    start = monotonic()
    tables = {"peaks": [], "summary": [], "effects": [], "funds": [], "size": []}
    for group in GROUPS:
        pieces = decide(data, group)
        for key, rows in zip(tables, pieces, strict=True):
            tables[key].extend(rows)
        print(
            group, pieces[-1][0]["positions"], round(monotonic() - start, 1), flush=True
        )
    return {k: pd.DataFrame(v) for k, v in tables.items()}
