"""把两个持有期、两种退出时钟、入场价和资金分配逐项分开。同一天的全部判断只读当时资料。"""

from __future__ import annotations

from itertools import product
from math import factorial

import numpy as np
import pandas as pd

from . import (
    balance,
    bridge,
    limits,
    sequence,
)
from . import (
    compact as co,
)
from . import (
    design as d,
)
from . import (
    portfolios as pf,
)

PIN = "0be582f4aa65cb79e730bf2ee72b2de3159f8665deda6505427988ee85053f14"
SCENES = ("matched", "direct", "joint", "late", "joint_late")
ENDPOINTS = ("gain", "score")
EFFECTS = ("amplitude", "other_clock", "leader", "breakout_and_lift", "allocation")
METRICS = ("log", "gain", "dd", "win", "sharpe", "n", "top3")
UPPER = tuple(
    f"U_{k}_{r}_{s}"
    for k, r, s in product(
        d.FAMILY, ("free", "spread", "full"), ("gain", "score", "sharpe")
    )
)
KEY = tuple(
    f"Q_{k}_{method}"
    for k, method in product(d.FAMILY, ("fixed", "drift", "signal", "trim", "even"))
)
GROUP = (*KEY, *UPPER)
CORE = (
    "B_KK_atr50_25",
    "B_KK_atr33_25",
    "B_GK_atr50_25",
    "B_GK_atr33_25",
    "F_KK_6_25",
    "F_GK_6_25",
    "ST_KK_free_reg",
    "ST_GK_free_reg",
    "ST_KK_spread_reg",
    "ST_GK_spread_reg",
    "BL_KK_nosix_reg",
    "BL_GK_nosix_reg",
    "C_KK_main",
    "X_KK_one6",
    "X_GK_one6",
)
TAG = (*d.OLD, *CORE, *GROUP)


def plan(key, endpoint, bits):
    # 资金从原方案起，K 对应第一只时间短的账户，另一侧用原 K15W 或 G。
    a, b = balance.arms(key, "fast")
    a = a._replace(life=5)
    b = b._replace(life=7)
    if bits & 1:
        a = a._replace(clock=7, start=2, lookback=1, clock_lift=1)
    if bits & 2:
        b = (
            b._replace(clock=2, start=5, lookback=3, clock_lift=1)
            if endpoint == "gain"
            else b._replace(clock=5, start=4, lookback=1, clock_lift=1)
        )
    if bits & 4:
        a = a._replace(leader=60)
    if bits & 8:
        a = (
            a._replace(breakout=0, life_b=3, trail_b=4)
            if endpoint == "gain"
            else a._replace(breakout=50, life_b=5, trail_b=1, lift=25)
        )
    if bits & 16:
        if endpoint == "gain":
            return d.Pair(a, b, 50, -25, 8) if key == "KK" else d.Pair(b, a, 50, 25, 8)
        return d.Pair(a, b, 55, 0, 4) if key == "KK" else d.Pair(b, a, 45, 0, 4)
    return balance.pair(key, a, b, 25)


def policies():
    out = {}
    for key in d.FAMILY:
        out[f"Q_{key}_fixed"] = plan(key, "gain", 0)
        p = plan(key, "gain", 3)
        out[f"Q_{key}_drift"] = p
        out[f"Q_{key}_signal"] = plan(key, "score", 3)
        out[f"Q_{key}_even"] = d.Pair(p.left, p.right)
        # 另一侧在正负一倍波幅时先出一半，若不触发则保留到期或转弱条件。
        side = p.right if key == "KK" else p.left
        y = side._replace(**bridge.VARIANTS["atr50"])
        out[f"Q_{key}_trim"] = (
            d.Pair(p.left, y, 50, -25) if key == "KK" else d.Pair(y, p.right, 50, 25)
        )
    assert set(KEY) == set(out)
    return out


def attach(env):
    pf.attach(env)
    _, extra = limits.policies()
    env.policy.update(extra)
    env.policy.update(policies())
    return env


def changes(env, plans):
    t = env.t
    lo = t.day.searchsorted(d.b.G)
    pairs = []
    labels = []
    edges = []
    for key, endpoint in product(d.FAMILY, ENDPOINTS):
        z = [plan(key, endpoint, i) for i in range(32)]
        if key == "KK":
            assert z[-1] == env.policy[f"U_KK_free_{endpoint}"]
        assert (
            z[3] == plans[f"Q_{key}_" + ("drift" if endpoint == "gain" else "signal")]
        )
        edges.append((key, endpoint, len(pairs)))
        pairs.extend([d.baseline(key), *z])
        labels.extend(
            dict(
                family=key,
                end=endpoint,
                bits=i,
                **{k: int(i >= 0 and (i >> j) & 1) for j, k in enumerate(EFFECTS)},
            )
            for i in range(-1, 32)
        )
    job = co.packs(t, pairs)
    surface = []
    terms = []
    for mode in SCENES:
        z = co.evaluate(t, lo, job, env.tr, mode)[0]
        frame = pd.DataFrame(z, columns=co.FIELDS).assign(log=np.log1p(z[:, 1]))
        surface.append(
            pd.concat([pd.DataFrame(labels), frame], axis=1).assign(mode=mode)
        )
        for family, endpoint, start in edges:
            raw = frame.iloc[start : start + 33][list(METRICS)].to_numpy()
            data = raw[1:]
            values = np.zeros((6, len(METRICS)))
            values[0] = raw[1] - raw[0]
            for k in range(5):
                for i in range(32):
                    if i & (1 << k):
                        continue
                    n = i.bit_count()
                    weight = factorial(n) * factorial(4 - n) / factorial(5)
                    values[k + 1] += weight * (data[i + (1 << k)] - data[i])
            np.testing.assert_allclose(
                values.sum(axis=0), raw[-1] - raw[0], atol=1.0e-10
            )
            for name, row in zip(("horizon", *EFFECTS), values, strict=True):
                terms.append(
                    dict(
                        mode=mode,
                        family=family,
                        end=endpoint,
                        effect=name,
                        **dict(zip(METRICS, row, strict=True)),
                    )
                )
    return dict(
        effects=pd.DataFrame(terms), factorial=pd.concat(surface, ignore_index=True)
    )


def wave(t, n):
    z = np.zeros(len(t.day))
    for i in np.flatnonzero(t.code >= 0):
        if i + 1 < n:
            continue
        c = t.code[i]
        y = t.bars[i + 1 - n : i + 1, c, :5]
        if (y <= 0).any():
            continue
        diff = np.maximum(y[:, 2], y[:, 0]) - np.minimum(y[:, 3], y[:, 0])
        z[i] = 100 * np.mean(diff / y[:, 0])
    return z


def sensitivity(env):
    t = env.t
    lo = t.day.searchsorted(d.b.G)
    tags = [
        "U_KK_free_gain",
        "U_KK_free_score",
        "Q_KK_drift",
        "Q_KK_signal",
        "Q_GK_drift",
        "Q_GK_signal",
    ]
    pool = [env.policy[tag] for tag in tags]
    for p in pool:
        assert {p.left.clock, p.right.clock} in ({7, 2}, {7, 5}) and not (
            p.left.scaled or p.right.scaled
        )
    job = co.packs(t, pool)
    notes = []
    for n in (5, 10, 15, 20):
        tr = wave(t, n)
        if n == 10:
            np.testing.assert_array_equal(tr, env.tr)
        for unit, mode in product((0.5, 0.75, 1.0, 1.25, 1.5, 2.0), SCENES):
            value = co.evaluate(t, lo, job, unit * tr, mode)[0]
            for tag, r in zip(tags, value, strict=True):
                notes.append(
                    dict(
                        tag=tag,
                        window=n,
                        unit=unit,
                        mode=mode,
                        **dict(zip(co.FIELDS, r, strict=True)),
                    )
                )
    return pd.DataFrame(notes)


def run(env):
    d.verify("ROUTE_PLAN.md", PIN)
    attach(env)
    book = policies()
    out, packed = bridge.ledgers(env, book, multi=True)
    out.update(changes(env, book))
    out["threshold"] = sensitivity(env)
    out["prefix"] = sequence.clock_checks(env, KEY)
    out.update(sequence.cold(env, (*d.OLD, *KEY)))
    return out, {*packed, "restarts"}
