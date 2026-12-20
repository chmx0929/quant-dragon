"""快侧累计波动，慢侧两种独立指令。每个持仓决策只用当天收盘可得的量价和首名。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from . import (
    bridge,
    funds,
    route,
    sequence,
    suite,
)
from . import (
    compact as co,
)
from . import (
    design as d,
)
from . import (
    extended as ext,
)

PIN = "73faa43030875139e5a9d4e63960fa92a1a11fa3edf71950a0cc95c5ae5e89c9"
SPLITS = (0, 25, 50, 75, 100, -1, -2)
WEIGHTS = (
    (35, 35, 4),
    (50, 50, 4),
    (65, 65, 4),
    (25, 75, 4),
    (35, 65, 4),
    (50, 75, 10),
)
WINDOWS = ("matched", "direct", "five", "joint", "late", "joint_late")
KEYS = "fast slow watch lookback split quote".split()


def model(family, fast=5, slow=7, watch=4, lookback=3, split=50, quote=0, weight=1):
    assert family in ("KK", "GK") and fast != slow
    kk = family == "KK"
    p = route.plan(family, "gain", 3)
    a, b = (p.left, p.right) if kk else (p.right, p.left)
    a = a._replace(life=fast)
    if quote:
        a = a._replace(leader=60)
        a = (
            a._replace(breakout=0, trail_b=4)
            if quote == 1
            else a._replace(breakout=50, life_b=5, trail_b=1, lift=25)
        )
    b = b._replace(life=slow, clock_lift=1)
    if split == 0:
        b = b._replace(clock=2, start=max(watch + 1, lookback + 1), lookback=lookback)
    elif split == 100:
        b = b._replace(clock=5, start=watch, lookback=1)
    else:
        b = b._replace(
            clock={-1: 9, -2: 10}.get(split, 8),
            start=watch,
            lookback=lookback,
            first=max(0, split),
        )
    active, quiet, n = WEIGHTS[weight]
    return (
        funds.reweight(d.Pair(a, b), n, active, quiet)
        if kk
        else funds.reweight(d.Pair(b, a), n, 100 - active, 100 - quiet)
    )


def reference(family):
    return f"Q_{family}_even"


def name(family, split):
    return f"J_{family}_" + (
        "either" if split == -1 else "both" if split == -2 else f"part{split}"
    )


def centers():
    return {name(f, s): model(f, split=s) for f, s in product(d.FAMILY, SPLITS)}


def select(env):
    lo = env.t.day.searchsorted(d.b.G)
    params = []
    ix = []
    bank = {}
    for fast, slow, watch, lookback, split, quote, family, weight in product(
        (4, 5, 7),
        (7, 8, 9),
        (3, 4, 5),
        (2, 3, 4),
        SPLITS,
        range(3),
        d.FAMILY,
        range(len(WEIGHTS)),
    ):
        if fast == slow:
            continue
        p = model(family, fast, slow, watch, lookback, split, quote, weight)
        ix.append(bank.setdefault(p, len(bank)))
        params.append((fast, slow, watch, lookback, split, quote, family, weight))
    assert len(params) == 18144
    spec = pd.DataFrame(params, columns=KEYS + ["family", "weight"])
    spec["id"] = ix
    print("分批局部交叉", len(spec), "规则", len(bank), flush=True)
    job = co.packs(env.t, bank)
    values = []
    for mode in WINDOWS:
        v = co.evaluate(env.t, lo, job, env.tr, mode)[0]
        values.append(v[ix])
        for k in d.FAMILY:
            ref = env.pair(reference(k), mode=mode)[1]
            row = v[bank[model(k, split=0)]]
            for field in ("n", "gain", "dd", "win", "vol", "sharpe"):
                np.testing.assert_allclose(
                    ref[field], row[co.FIELDS.index(field)], atol=1e-9
                )
    score = np.stack(values)
    base = np.array([bank[model(k, split=0)] for k in d.FAMILY])
    rev = np.array(list(bank.values()))
    base_idx = np.array([ix.index(i) for i in base])
    assert np.all(rev == np.arange(len(rev)))
    rel = (
        score[:, :, 0]
        - score[:, base_idx, 0][
            :, np.repeat(np.arange(2), len(WEIGHTS)).tolist() * (len(ix) // 12)
        ]
    )
    mix = rel.mean(axis=0) * 0.5 + rel.min(axis=0) * 0.3 + rel[0] * 0.2
    viable = (score[:, :, 4].min(axis=0) * 242 / (len(env.t.day) - lo)) >= 8
    spec["viable"] = viable
    spec["robust"] = mix
    for i, mode in enumerate(WINDOWS):
        for j, field in enumerate(co.FIELDS):
            spec[(mode + "_" if i else "") + field] = score[i, :, j]
    joined = spec.groupby(KEYS, as_index=False).agg(
        valid=("viable", "min"),
        count=("id", "size"),
        mean_score=("robust", "mean"),
        weak_score=("robust", "min"),
        mean_sharpe=("sharpe", "mean"),
        mean_gain=("gain", "mean"),
        max_dd=("dd", "max"),
    )
    assert joined["count"].eq(12).all()
    # 先跨族和六档资金取均值，均分高者优先。最弱档只用于同分排序。
    picks = []
    for kind in ("any", "split"):
        ok = joined.valid & (
            joined.split.isin((25, 50, 75)) if kind == "split" else True
        )
        best = (
            joined[ok]
            .sort_values(["mean_score", "weak_score"], ascending=False, kind="stable")
            .iloc[0]
        )
        for family in d.FAMILY:
            valid = spec.viable & spec.family.eq(family)
            if kind == "split":
                valid &= spec.split.isin((25, 50, 75))
            part = spec.loc[valid]
            mask = valid & spec.weight.eq(1)
            for field in KEYS:
                mask &= spec[field].eq(best[field])
            assert mask.sum() == 1
            for goal, key in (
                ("family", "robust"),
                ("gain", "gain"),
                ("risk", "sharpe"),
                ("shared", None),
            ):
                row = spec[mask].iloc[0] if not key else part.loc[part[key].idxmax()]
                picks.append(dict(tag=f"J_{family}_{kind}_{goal}", **row.to_dict()))
    return dict(surface=spec, common=joined, picks=pd.DataFrame(picks))


def policies(picks):
    bank = centers()
    for _, row in picks.iterrows():
        bank[row.tag] = model(row.family, *[int(row[k]) for k in KEYS + ["weight"]])
    return bank


def attach(env):
    d.verify("JOINT_PLAN.md", PIN)
    funds.attach(env)
    book = policies(suite.table("picks", "joint"))
    env.policy.update(book)
    return book


def run(env):
    d.verify("JOINT_PLAN.md", PIN)
    funds.attach(env)
    for f in d.FAMILY:
        assert model(f, split=0) == env.policy[reference(f)]
        assert model(f, split=100) == env.policy[f"P_even_Q_{f}_signal"]
    data = select(env)
    book = policies(data["picks"])
    out, units = bridge.ledgers(env, book, multi=True)
    stats = out["overview"].set_index("tag")
    keys = ["n", "win", "gain", "dd", "vol", "sharpe", "top3"]
    baseline = data["picks"].set_index("tag")
    np.testing.assert_allclose(
        stats.loc[baseline.index, keys], baseline[keys], atol=1e-9
    )
    for fam in d.FAMILY:
        for part, tag in [(0, reference(fam)), (100, f"P_even_Q_{fam}_signal")]:
            np.testing.assert_allclose(
                stats.loc[name(fam, part), keys].to_numpy(float),
                ext.overview().loc[tag, keys].to_numpy(float),
                atol=1e-9,
            )
    out.update(data)
    out["prefix"] = sequence.clock_checks(env, book)
    out.update(sequence.cold(env, (*d.OLD, *book)))
    return out, {*units, "surface", "restarts", "common"}
