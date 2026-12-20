"""从固定签名的候选表还原错期组合，保留成交、资金和跨年委托的完整账本。"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from . import bridge, sequence, simple, spread, suite
from . import compact as co
from . import design as d
from . import readouts as ro

MOVING = (
    "any",
    "spread",
    "free",
    "loose",
    "off",
    "original",
    "fixed",
    "base_spread",
    "base_free",
    "fixed_free",
)
TARGETS = (
    "spread",
    "free",
    "loose",
    "off",
    "any",
    "original",
    "base_spread",
    "base_free",
    "fixed_free",
)
FOCUS = tuple(
    [
        f"T_{k}_{name}_{n}"
        for k in d.FAMILY
        for name in ("original", "fixed")
        for n in (6, 7)
    ]
    + [f"ST_{k}_{s}_reg" for k in d.FAMILY for s in TARGETS]
    + [
        f"SR_{k}_{s}_{m}"
        for k in d.FAMILY
        for s in ("spread", "free", "original", "base_free")
        for m in ("w3", "w5")
    ]
)


def policies():
    decision = suite.table("choices", "spread")
    quotes = spread.inputs()
    index = decision[decision.metric == "smooth"].set_index(["window", "kind"])
    assert index.index.is_unique
    bank = {}
    for key in d.FAMILY:

        def pick(section, name):
            return spread.build(
                key, spread.META[int(index.at[(section, name), "id"])], quotes[section]
            )

        for spec in spread.ADDITIONAL:
            bank[f"T_{key}_{spec[0]}_{spec[3]}"] = spread.build(
                key, spec, quotes["early"]
            )
        for name in decision.kind.unique():
            for span in ("reg", "early", "long", "recent"):
                bank[f"ST_{key}_{name}_{span}"] = pick(span, name)
            if name in MOVING:
                for method, schedule in simple.bounds()[1].items():
                    bank[f"SR_{key}_{name}_{method}"] = {
                        date: pick(w, name) for w, date in schedule.items()
                    }
    assert set(FOCUS) <= set(bank)
    return bank


def run(env):
    bank = policies()
    out, packed = bridge.ledgers(env, bank, multi=True)
    out.update(sequence.plan_checks(env, out["annual"], bank))
    out["prefix"] = sequence.clock_checks(env, FOCUS)
    out.update(sequence.cold(env, (*d.OLD, *FOCUS)))
    fixed = {k: p for k, p in bank.items() if not isinstance(p, dict)}
    t = env.t
    lo = t.day.searchsorted(d.b.G)
    frame = spread.amounts(t, lo, env.tr, co.packs(t, list(fixed.values())))
    matched = out["overview"].set_index("tag").loc[list(fixed)]
    np.testing.assert_allclose(matched.trigger6, frame["day6"], atol=1.0e-9)
    out["exposure"] = pd.DataFrame(dict(tag=list(fixed), **frame))
    choice = suite.table("choices", "spread").query(
        "window=='reg' and metric=='smooth'"
    )
    for r in choice.itertuples():
        for k in d.FAMILY:
            tag = f"ST_{k}_{r.kind}_reg"
            for field in ("gain", "dd", "sharpe"):
                np.testing.assert_allclose(
                    matched.at[tag, field], getattr(r, k + "_" + field), atol=1.0e-9
                )
    return out, {*packed, "walk_year", "restarts"}


def attach(env):
    ro.attach(env)
    env.policy.update(policies())
    return env


def gather(key, tags=None):
    group = suite.table(key, "portfolios")
    if tags is not None:
        group = group[group.tag.isin(tags)]
        if set(tags) == set(group.tag.unique()):
            return group.copy()
    return pd.concat([ro.gather(key, tags), group], ignore_index=True)


def split(key, tags):
    df = gather(key, tags)
    result = {k: g for k, g in df.groupby("tag")}
    assert set(result) == set(tags)
    return result


@lru_cache(None)
def overview():
    z = gather("overview")
    assert not z.tag.duplicated().any()
    return z.set_index("tag")
