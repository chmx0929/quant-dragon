"""错期组合使用相同故障日历与归因。独立重算先减突破预算对可开仓时机、收益和回撤的影响。"""

from __future__ import annotations

from dataclasses import replace
from itertools import product

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import metrics

from . import design as d
from . import diagnosis, impact, stress
from . import portfolios as pf
from . import shocks as sh

FIX = tuple(
    tag
    for tag in pf.FOCUS
    if not tag.startswith("SR_") and "base_" not in tag and "_off_" not in tag
)
SAMPLE = tuple(k for k in FIX if k.startswith(("T_", "ST_")) and "fixed_free" not in k)
CORE = tuple([*d.OLD, *pf.FOCUS])


def reserve(env):
    rows = []
    names = tuple(dict.fromkeys([*diagnosis.NAMES, *FIX]))
    t = env.t
    for scale in (1.0, 0.75, 0.50):
        budget = t.budget.copy()
        budget[:, :, t.leg == 1] *= scale
        small = replace(env, t=t._replace(budget=budget))
        small.tr = env.tr
        small.policy = env.policy
        for tag, (origin, mode) in product(
            names,
            [(d.b.G, k) for k in ("matched", "direct", "joint", "late", "joint_late")]
            + [(d.b.R, "matched"), (d.b.MAIN, "matched")],
        ):
            if mode == "matched" and origin == d.b.G:
                g, details = small.inspect(tag)
                if scale == 1.0:
                    np.testing.assert_allclose(
                        g.nav.iloc[-1], 1 + pf.overview().at[tag, "gain"], atol=1.0e-9
                    )
                bv = details["deals"]
                top = bv.growth.nlargest(3).sum() / bv.growth.sum()
            else:
                g = small.pair(tag, origin, mode)[0]
                top = np.nan
            rows.extend(
                dict(
                    tag=tag,
                    scale=scale,
                    origin=origin,
                    mode=mode,
                    top3=top if v["year"] == 0 else np.nan,
                    **v,
                )
                for v in metrics.years(g)
            )
    return pd.DataFrame(rows)


def run(env):
    pf.attach(env)
    tags = CORE
    out, packed = stress.test(env, tags, pf)
    deals = pf.split("deals", tags)
    jobs = sh.Tests(env, pf.FOCUS)
    out.update(impact.differences(deals, pf))
    out.update(group=impact.focus(jobs, deals))
    out.update(impact.timing(jobs))
    out.update(impact.blocks(jobs, pf))
    out["unilateral"] = impact.unilaterals(jobs, pf)
    out.update(diagnosis.distribution(env, pf.FOCUS, pf))
    out.update(diagnosis.fault_split(env, sh.Tests(env, FIX)))
    print("共同、单边错单和拆分延迟已复核", flush=True)
    out["paired"] = diagnosis.pairs(env, sh.Tests(env, SAMPLE))
    out["reserve"] = reserve(env)
    return out, {
        *packed,
        "draw",
        "frozen_days",
        "each",
        "age_hist",
        "sources",
        "single_shift",
        "group",
        "reserve",
    }
