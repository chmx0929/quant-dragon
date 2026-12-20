"""续期、错位退出及前夜预留的候选。选出的 4/7 结构已经看过全段，标签区分回看高点和原样重放。"""

from __future__ import annotations

from itertools import product

import numpy as np

from . import local
from . import rules as r

G10 = r.Funds(8, 25, 75, 10)
F10 = r.Funds(1, 25, 75, 10)
G15 = r.Funds(8, 25, 75, 15)
FUNDS = (
    r.Funds(),
    r.KK,
    r.Funds(8, 25, 75, 4),
    G10,
    r.Funds(8, 25, 75, 20),
    F10,
    r.Funds(3, 25, 75),
    r.Funds(8, 35, 65, 10),
)
EXTS = (
    "days",
    "levels",
    "quality",
    "terms",
    "sizing",
    "funds",
    "prices",
    "dual",
    "trim",
)
KEYS = ("base", "extend", "serial", "both", "half")


def anchor(kind="half", money=G10, slow=3, **kw):
    a = r.side(
        0,
        life=4,
        style=4,
        hold=7,
        quality=3,
        market=5,
        hurdle=0,
        edge=40,
        surround=-10,
        strong=15,
        start=2,
        extra=4,
        share=50,
        parallel=50,
        cap=625,
        improve=1,
        unit=100,
    )
    if kind == "base":
        a = a._replace(style=0, parallel=0, share=100)
    elif kind == "extend":
        a = a._replace(style=3, parallel=0, share=100)
    elif kind == "serial":
        a = a._replace(parallel=0, share=100)
    elif kind == "serial_part":
        a = a._replace(parallel=0)
    elif kind == "both":
        a = a._replace(parallel=100, share=100)
    elif kind == "swap":
        a = a._replace(style=1)
    elif kind == "idle":
        a = a._replace(style=8)
    elif kind == "cash":
        a = a._replace(style=9)
    elif kind == "peak":
        a = a._replace(unit=115, cap=63, weak=-35, share=100, parallel=0, bid_adj=-15)
    elif kind != "half":
        raise KeyError(kind)
    b = r.side(1, 7, style=0, fallback=slow, share=50 if slow == 3 else 100)
    return r.Plan(a._replace(**kw), b, money)


def stage():
    return dict(
        R47=local.main(),
        R47_less=local.main(kind="limited"),
        R47_serial=local.main(kind="serial"),
        R47_slow=local.main(half=False),
        R47_none=local.main(kind="fixed"),
        R47_extend=local.main(kind="extension"),
        D_peak=anchor("peak", G15),
        D_fixed=anchor("base"),
        D_extend=anchor("extend"),
        D_serial=anchor("serial"),
        D_serial_part=anchor("serial_part"),
        D_whole=anchor("both"),
        D10=anchor(),
        D4=anchor(money=r.KK),
        D_flat=anchor(money=r.Funds()),
        D_calm4=anchor(money=FUNDS[2]),
        D20=anchor(money=FUNDS[4]),
        D_mkt=anchor(money=FUNDS[6]),
        D15=anchor(money=G15),
        D10_no_lead=anchor(both=2),
        D10_no_break=anchor(both=0),
        D10_no_slow=anchor(slow=2),
        D_cash=anchor("idle"),
        D_swap=anchor("swap"),
        D_due=anchor("cash"),
        D_exact=anchor(extra=0),
        D_more=anchor(unit=115),
    )


def changed(p, group):
    if group == "days":
        return dict(
            kind=KEYS,
            money=(0, 1, 3, 6),
            where=(0, 1, 2),
            length=range(2, 9),
            plus=range(6),
            slow=range(5, 10),
            lb=(2, 3, 4, 5),
        ), ("length", "plus", "slow", "lb")
    if group == "levels":
        return dict(
            kind=("extend", "serial", "half"),
            money=(1, 3),
            hold=(3, 4, 5, 7),
            market=(0, 1, 2, 3, 4, 5, 6),
            strength=(0, 5, 10, 15, 20, 25, 35, 50),
            near=(-50, -25, -15, -10, -5, 0, 10, 25),
            extra=(1, 2, 3, 4, 5),
        ), ("strength", "near", "extra")
    if group == "quality":
        return dict(
            kind=("serial", "both", "half"),
            money=(1, 3),
            quality=range(1, 8),
            hold=(3, 4, 5, 7),
            start=range(1, 5),
            edge=(-25, 0, 10, 20, 30, 40, 50, 75),
            hurdle=(-25, -10, 0, 10, 25),
            hit=(0, 1),
        ), ("start", "edge", "hurdle")
    if group == "terms":
        return dict(
            kind=("extend", "serial", "half", "both"),
            money=(0, 1, 3, 6),
            life=(3, 4, 5),
            extra=(2, 3, 4, 5),
            base=(2, 3, 4),
            second=(5, 6, 7, 8),
            slow=(2, 3),
            strong=(0, 15, 25, 50),
            near=(-25, -10, 0),
            side=(0, 1, 2),
        ), ("life", "extra", "base", "second", "strong", "near")
    if group == "sizing":
        return dict(
            kind=("half",),
            money=(1, 2, 3, 4),
            hurdle=(-20, 0, 20),
            amount=(25, 33, 50, 67, 75, 100),
            cap=(50, 60, 625, 70, 75, 90, 100),
            share=(25, 33, 50, 67, 75, 100),
            quote=(-25, 0, 15, 25, 50),
            unit=(75, 85, 100, 115, 125),
        ), ("amount", "cap", "share", "quote", "unit")
    if group == "funds":
        return dict(
            kind=("extend", "serial", "half", "both"), cash=range(len(local.cashbook()))
        ), ()
    if group == "prices":
        return dict(
            kind=("extend", "serial", "half", "both"),
            money=(1, 3),
            price=(20, 35, 40, 45, 50, 55, 60, 65, 75, 100),
            offset=(20, 35, 40, 45, 50, 55, 60, 65, 75, 100),
            a=(0, 10, 20, 30, 40, 50, 75),
            b=(0, 10, 20, 30, 40, 50, 75),
            sell=(0, 1, 2, 3),
        ), ("price", "offset", "a", "b")
    if group == "dual":
        return dict(
            kind=("half", "serial"),
            money=(1, 3),
            second=(4, 5, 6, 7, 8),
            length=(3, 4, 5, 6),
            hold=(3, 4, 5, 7),
            quality=(1, 3, 5),
            strong=(0, 15, 25, 50),
            split=(50, 100),
            mode=(1, 3, 4, 5, 6, 7),
            budget=(0, 50, 100),
        ), ("second", "length", "strong")
    if group == "trim":
        return dict(
            kind=("half", "serial", "both"),
            money=(1, 3),
            exit=(0, 1, 2, 3),
            style=(1, 4, 5, 6, 7),
            weak=(-100, -75, -50, -25, 0),
            risk=(0, 100, 150, 200),
            early=(0, 1),
            hold=(3, 4, 5, 7),
            quality=(1, 3, 5),
            trail=(1, 2, 3, 4),
        ), ("weak", "risk", "trail")
    raise KeyError(group)


def axes(group):
    return changed(None, group)


def model(group, x):
    w = local.cashbook()[x["cash"]] if group == "funds" else FUNDS[x["money"]]
    p = anchor(x["kind"], w)
    f, s = p.left, p.right
    if group == "days":
        f = f._replace(
            life=x["length"], extra=x["plus"], life_b=x["lb"], both=x["where"]
        )
        s = s._replace(life=x["slow"])
    if group == "levels":
        f = f._replace(
            hold=x["hold"],
            market=x["market"],
            strong=x["strength"],
            surround=x["near"],
            extra=x["extra"],
        )
    if group == "quality":
        f = f._replace(
            hold=x["hold"],
            quality=x["quality"],
            start=x["start"],
            edge=x["edge"],
            hurdle=x["hurdle"],
            improve=x["hit"],
        )
    if group == "terms":
        f = f._replace(
            life=x["life"],
            extra=x["extra"],
            life_b=x["base"],
            strong=x["strong"],
            surround=x["near"],
            both=x["side"],
        )
        s = s._replace(
            life=x["second"], fallback=x["slow"], share=50 if x["slow"] == 3 else 100
        )
    if group == "sizing":
        f = f._replace(
            hurdle=x["hurdle"],
            parallel=x["amount"],
            cap=x["cap"],
            share=x["share"],
            bid_adj=x["quote"],
            unit=x["unit"],
        )
    if group == "prices":
        lift0, lift1 = ((40, 25), (0, 0), (25, 40), (50, 50))[x["sell"]]
        f = f._replace(lead=x["price"], br=x["a"], lift=lift0, wait=2 if lift0 else 0)
        s = s._replace(lead=x["offset"], br=x["b"], lift=lift1, wait=2 if lift1 else 0)
    if group == "dual":
        f = f._replace(life=x["length"])
        style = x["mode"]
        s = s._replace(
            style=style,
            life=x["second"],
            fallback=0,
            hold=x["hold"],
            quality=x["quality"],
            strong=x["strong"],
            share=x["split"],
            parallel=x["budget"] if style != 3 else 0,
            cap=625,
            edge=40,
            market=5,
            surround=-10,
            improve=1,
        )
    if group == "trim":
        f = f._replace(
            style=x["style"],
            weak=x["weak"],
            guard=x["risk"],
            improve=x["early"],
            hold=x["hold"],
            quality=x["quality"],
            trail=x["trail"],
        )
        s = s._replace(fallback=x["exit"], share=50 if x["exit"] == 3 else 100)
    return r.Plan(f, s, w)


def recover(group, idx):
    a, _ = axes(group)
    sel = np.unravel_index(idx, tuple(map(len, a.values())))
    return model(group, {k: v[i] for i, (k, v) in zip(sel, a.items(), strict=True)})


def setup(group):
    a, _ = axes(group)
    n = int(np.prod(list(map(len, a.values()))))
    sides = {}
    weights = {}
    jobs = np.empty((n, 3), np.int32)
    for j, vals in enumerate(product(*a.values())):
        m = model(group, dict(zip(a, vals, strict=True)))
        jobs[j] = (
            sides.setdefault(m.left, len(sides)),
            sides.setdefault(m.right, len(sides)),
            weights.setdefault(m.funds, len(weights)),
        )
    return np.array(list(sides), np.int32), np.array(list(weights), np.int32), jobs
