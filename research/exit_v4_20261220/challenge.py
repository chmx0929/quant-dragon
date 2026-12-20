"""对同一批新旧候选施加统一买卖故障、退出年龄、区间和择优反证。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

from . import allpaths as ap
from . import design as d
from . import (
    diagnosis,
    family,
    impact,
    inference,
    limits,
    partial,
    route,
    stress,
    suite,
)
from . import (
    shocks as sh,
)


def sample(env, records):
    data = defaultdict(list)
    for mode in inference.SCENES:
        panels, rows = inference.paths(env, route.TAG, mode, ap, records)
        inference.sample(panels, mode, data)
        data["annual"].extend(rows)
    return {k: pd.DataFrame(rows) for k, rows in data.items()}


def selection(source=ap, tags=route.TAG):
    env = suite.table("envelope", "family")
    vals = source.gather("nav")
    panel = vals.pivot(index="day", columns="tag", values="nav")
    table = family.contributions(panel.index.to_numpy(), panel.T.to_numpy())
    sig = family.exact.signs(15)
    assert not panel.isna().values.any()
    result = []
    for j, k in enumerate(family.RISK):
        adjusted = family.exact.maxima(table[j], np.zeros(15), False)
        filled = np.maximum(env[k + "_eight"], adjusted)
        for base in family.BASES:
            ref = table[j, panel.columns.get_loc(base)]
            benchmark = sig @ ref
            for tag in tags:
                if tag == base:
                    continue
                x = table[j, panel.columns.get_loc(tag)] - ref
                delta = x.sum()
                direct = sig @ x
                solo = (direct >= delta - 1.0e-9).mean()
                every = (filled - benchmark >= delta - 1.0e-9).mean()
                assert every >= solo
                result.append(
                    dict(
                        tag=tag,
                        base=base,
                        metric=k,
                        delta=delta,
                        quarters=len(x),
                        positive=(x > 1.0e-9).sum(),
                        solo=solo,
                        corrected=every,
                    )
                )
    return pd.DataFrame(result)


def shared(jobs, ledger):
    rows = []
    existing = {
        k: g.query("sell>0 and growth>0").nlargest(3, "growth").buy.to_numpy(int)
        for k, g in ledger.items()
    }
    reference = ("v4", "Four_H_Kpair", "Four_H_G50")
    common1 = np.unique(np.concatenate([existing[k] for k in d.OLD]))
    common2 = np.unique(np.concatenate(list(existing.values())))
    for tag in jobs.tags:
        tests = {"old": common1, "all": common2}
        tests.update(
            {base: np.union1d(existing[tag], existing[base]) for base in reference}
        )
        for name, days in tests.items():
            ev = jobs.empty(1)
            slots = jobs.t.day.searchsorted(days)
            np.testing.assert_array_equal(jobs.t.day[slots], days)
            ev[0, slots, 0] = -1
            for arm in dict.fromkeys([tag, *reference]):
                v = jobs.many(arm, ev)[0]
                rows.append(
                    dict(
                        tag=tag,
                        trial=name,
                        account=arm,
                        count=len(days),
                        days=" ".join(map(str, days)),
                        **dict(zip(sh.FIELDS, v, strict=True)),
                    )
                )
    return pd.DataFrame(rows)


def fractional(env):
    rows = []
    for tag in route.KEY:
        p = env.policy[tag]
        ref = {k: env.pair(tag, mode=k) for k in ("matched", "joint")}
        for mode, name, ratio in partial.TRIALS:
            r = partial.one(env, p, mode, name, ratio, ref[mode])[0]
            rows.append(dict(tag=tag, **r))
    existing = suite.table("cases", "partial")
    z = pd.concat(
        [existing[existing.tag.isin(route.TAG)], pd.DataFrame(rows)], ignore_index=True
    )
    assert set(z.tag) == set(route.TAG) - {"Original"}
    return z


def run(env):
    d.verify("ROUTE_PLAN.md", route.PIN)
    route.attach(env)
    data, packed = stress.test(env, route.TAG, ap)
    ledger = ap.split("deals", route.TAG)
    jobs = sh.Tests(env, route.TAG)
    data.update(impact.differences(ledger, ap))
    data["drop"] = impact.focus(jobs, ledger)
    data["common"] = shared(jobs, ledger)
    data.update(impact.timing(jobs))
    data.update(impact.blocks(jobs, ap))
    data["fractional"] = fractional(env)
    data["correction"] = selection()
    data["random_pairs"] = data.pop("relative")
    data.update(sample(env, data["scenes"]))
    keys = tuple(k for k in route.TAG if k in env.policy)
    data.update(diagnosis.distribution(env, keys, ap))
    data.update(limits.adjacent(env, keys))
    data.update(diagnosis.fault_split(env, sh.Tests(env, route.KEY)))
    data["paired"] = diagnosis.pairs(env, sh.Tests(env, route.KEY))
    return data, {
        *packed,
        "annual",
        "interval",
        "relative",
        "omit",
        "scaled",
        "sources",
        "drop",
        "common",
        "each",
        "single_shift",
        "neighbors",
        "age_hist",
        "draw",
        "frozen_days",
        "random_pairs",
    }
