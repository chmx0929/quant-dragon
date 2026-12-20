"""从资产分配的训练期标签重建新账户。切换只影响当天信号收盘确认的下一笔新预算。"""

from __future__ import annotations

from dataclasses import replace
from itertools import product

import numpy as np
import pandas as pd

from . import bridge, engine, route, sequence, sleeves, suite
from . import design as d

PIN = "a111c7e1dc98440cff1c9e65b1a28e79a19022e71a8f4e764b5075bfdc5df052"
ROOT = "Q_KK_even"
PEER = "Q_GK_even"
BASES = (
    *d.OLD[-2:],
    *[
        trial.format(fam)
        for fam, trial in product(
            d.FAMILY,
            [
                "Q_{}_even",
                "Q_{}_signal",
                "ST_{}_free_reg",
                "B_{}_atr50_25",
                "U_{}_free_score",
                "U_{}_free_gain",
            ],
        )
    ],
)
GRID = tuple(product((5, 10, 20), ((25, 50), (25, 75), (50, 75))))
MARKETS = ("matched", "direct", "joint", "late", "joint_late")


def reweight(p, n, a, b):
    assert n and min(a, b) >= 25 and max(a, b) <= 75
    return replace(p, span=n, middle=(a + b) / 2, shift=(a - b) / 2)


def attach(env):
    d.verify("FUNDS_PLAN.md", PIN)
    d.verify("SLEEVES_PLAN.md", sleeves.PIN)
    route.attach(env)
    sel = suite.table("selected", "sleeves").set_index(["tag", "kind", "window"])
    options, labels, _ = sleeves.options()
    bank = {}
    source = {}

    def saved(name, origin, allocation, policy):
        bank[name] = policy
        source[name] = (origin, allocation)

    def picked(tag, method, window):
        r = sel.loc[(tag, method, window), :]
        if window != "reg":
            assert r["last"] < d.b.EFFECTIVE[window]
        m, n, a, b = options[labels.index(r.label)]
        assert m == 0
        return reweight(env.policy[tag], n or 4, a, b)

    for tag in BASES:
        for kind in ("all", "fixed") if tag == ROOT else ("all",):
            schedule = {
                day: picked(tag, kind, name) for name, day in d.b.EFFECTIVE.items()
            }
            saved("P_" + kind + "_walk_" + tag, tag, kind + "_walk", schedule)
            saved(
                "P_" + kind + "_frozen_" + tag, tag, kind + "_frozen", schedule[d.b.G]
            )
            if tag == ROOT:
                saved(
                    "P_" + kind + "_seen_" + tag,
                    tag,
                    kind + "_seen",
                    picked(tag, kind, "reg"),
                )
    for n, (a, b) in GRID:
        p = reweight(env.policy[ROOT], n, a, b)
        if p in bank.values():
            assert n == 20 and a == 25 and b == 50
            continue
        saved(f"P_{n}_{a}_{b}", ROOT, "specified", p)
    for key in (ROOT, PEER, "Q_KK_signal", "Q_GK_signal"):
        p = env.policy[key]
        if key.endswith("signal"):
            saved("P_even_" + key, key, "equal", reweight(p, 4, 50, 50))
        if key == ROOT:
            continue
        a, b = (50, 75) if key.startswith("Q_KK_") else (50, 25)
        saved("P_10_" + key, key, "specified", reweight(p, 10, a, b))
    env.policy.update(bank)
    return bank, source


def cross(env, data, origins):
    details = suite.table("annual", "sleeves")
    z = data["annual"]
    tests = []
    for name, (base, allot) in origins.items():
        model = env.policy[name]
        for mode in MARKETS:
            g, _, x, y = env.pair(name, mode=mode)
            _, _, u, v = env.pair(base, mode=mode)
            # 只改本金调拨，两侧各自轨迹（包括预算比例和退出时间）完全不变。
            np.testing.assert_array_equal(x, u)
            np.testing.assert_array_equal(y, v)
            err = np.nan
            if allot != "specified":
                ref = details[
                    (details.tag == base)
                    & (details.allocation == allot)
                    & (details["mode"] == mode)
                ]
                now = z[(z.tag == name) & (z.origin == d.b.G) & (z["mode"] == mode)]
                fields = "w n gain dd win sharpe vol".split()
                a, b = [f.sort_values("year")[fields].to_numpy() for f in (now, ref)]
                np.testing.assert_allclose(a, b, atol=1e-9, rtol=1e-9)
                err = np.nanmax(np.abs(a - b))
            if isinstance(model, dict):
                for day in list(model)[1:]:
                    i = g.index.searchsorted(day)
                    before = {k: r for k, r in model.items() if k < day}
                    old = env.pair(before, mode=mode, cut=int(g.index[i + 1]))[0]
                    fields = "nav cash used release bought sold won held".split()
                    np.testing.assert_array_equal(old[fields], g.iloc[: i + 1][fields])
            tests.append(
                dict(
                    tag=name,
                    base=base,
                    allocation=allot,
                    mode=mode,
                    days=len(g),
                    error=err,
                )
            )
    return pd.DataFrame(tests)


def altered(env):
    # 每个窗口、系数仅由信号日晚的历史行情确定，不读取未来波幅。
    keys = [
        "P_10_50_75",
        "P_all_walk_Q_KK_even",
        "P_all_frozen_Q_KK_even",
        ROOT,
        PEER,
        "P_10_Q_GK_even",
    ]
    rows = []
    for n in (5, 10, 15, 20):
        tr = route.wave(env.t, n)
        for unit, tag, mode in product((0.5, 0.75, 1, 1.25, 1.5, 2), keys, MARKETS):
            g, m, _, _ = engine.view(env.t, env.policy[tag], mode=mode, tr=tr * unit)
            rows.append(dict(tag=tag, mode=mode, unit=unit, window=n, **m))
    return pd.DataFrame(rows)


def run(env):
    bank, origins = attach(env)
    print("追加资金轨迹", len(bank), flush=True)
    out, packed = bridge.ledgers(env, bank, multi=True)
    out["check"] = cross(env, out, origins)
    print("逐年配比及委托对照", len(out["check"]), flush=True)
    out["prefix"] = sequence.clock_checks(env, bank)
    out.update(sequence.cold(env, (*d.OLD, *bank)))
    out["threshold"] = altered(env)
    return out, {*packed, "restarts", "threshold"}
