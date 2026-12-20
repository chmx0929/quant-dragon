"""共同约束下的极值仅作上界诊断，给每条中心同样的邻域、成交压力和截断回放。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from . import (
    bridge,
    diagnosis,
    evidence,
    expand,
    frontier,
    impact,
    sequence,
    stress,
    suite,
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
from . import shocks as sh

REFERENCE = (
    "Four_H_Kpair",
    "Four_H_G50",
    "B_KK_atr50_25",
    "B_GK_atr50_25",
    "B_KK_atr33_25",
    "ST_KK_free_reg",
    "ST_GK_free_reg",
    "ST_KK_spread_reg",
    "ST_GK_spread_reg",
    "BL_KK_nosix_reg",
    "F_KK_6_25",
)


def policies():
    table = suite.table("choices", "frontier")
    book = {
        f"U_{r.family}_{r.rule}_{r.target}": frontier.restore(r._asdict())
        for r in table.itertuples()
    }
    return table, book


def neighbors(p):
    yield from expand.perturb(p)
    for value in (-5, 5):
        option = p.middle + value
        if min(option, 100 - option) > abs(p.shift):
            yield f"weight{value:+}", replace(p, middle=option)
        if p.shift and min(p.middle, 100 - p.middle) > abs(p.shift + value):
            yield f"shift{value:+}", replace(p, shift=p.shift + value)
        for side, leg in (("left", p.left), ("right", p.right)):
            if leg.first and 0 < leg.first + value < 100 - leg.second:
                shift = leg._replace(first=leg.first + value)
                yield f"{side}_first{value:+}", replace(p, **{side: shift})
            if leg.trail_b + value // 5 >= 0:
                shift = leg._replace(trail_b=leg.trail_b + value // 5)
                yield f"{side}_trail{value // 5:+}", replace(p, **{side: shift})
            if leg.loss1 and leg.win1 and leg.scaled:
                shift = leg._replace(
                    loss1=leg.loss1 + value * 0.05, win1=leg.win1 + value * 0.05
                )
                yield f"{side}_wave{value * 0.05:+}", replace(p, **{side: shift})


def adjacent(env, tags):
    labels = []
    swaps = []
    for tag in tags:
        seen = set()
        for label, p in neighbors(env.policy[tag]):
            if p in seen:
                continue
            seen.add(p)
            labels.append(dict(tag=tag, test=label))
            swaps.append(p)
    t = env.t
    lo = int(t.day.searchsorted(d.b.G))
    job = co.packs(t, swaps)
    frames = []
    for mode in ("matched", "direct", "joint", "late", "joint_late"):
        v = co.evaluate(t, lo, job, env.tr, mode)[0]
        z = pd.DataFrame(labels)
        z["mode"] = mode
        for i, k in enumerate(co.FIELDS):
            z[k] = v[:, i]
        frames.append(z)
    out = pd.concat(frames, ignore_index=True)
    center = out[out.test == "center"]
    neighbors_only = out[out.test != "center"]
    reported = []
    for (tag, mode), frame in neighbors_only.groupby(["tag", "mode"]):
        u = center[(center.tag == tag) & (center["mode"] == mode)].iloc[0]
        q = dict(tag=tag, mode=mode, n=len(frame))
        for col in ("gain", "dd", "win", "n", "sharpe"):
            z = frame[col]
            q.update(
                {
                    col + "_center": u[col],
                    col + "_median": z.median(),
                    col + "_min": z.min(),
                    col + "_max": z.max(),
                    col + "_weak": frame.at[
                        z.idxmax() if col == "dd" else z.idxmin(), "test"
                    ],
                }
            )
        reported.append(q)
    return dict(neighbors=out, ranges=pd.DataFrame(reported))


def run(env):
    pf.attach(env)
    table, book = policies()
    out, packed = bridge.ledgers(env, book, multi=True)
    # 重复入围按原始名称存年度表；压力与截断只跑一遍完全相同的参数。
    source = {}
    mapping = {k: source.setdefault(p, k) for k, p in book.items()}
    aliases = pd.DataFrame(mapping.items(), columns=["tag", "tested"])
    out["aliases"] = aliases
    tags = (*list(source.values()), *REFERENCE)

    class Local:
        @classmethod
        def overview(cls):
            return all_stats

    all_stats = pd.concat([pf.overview(), out["overview"].set_index("tag")])
    for row in table.itertuples():
        tag = f"U_{row.family}_{row.rule}_{row.target}"
        cols = "gain dd n win sharpe top3 top1".split()
        np.testing.assert_allclose(
            all_stats.loc[tag, cols].to_numpy(float),
            [getattr(row, k) for k in cols],
            atol=1.0e-9,
            rtol=1.0e-10,
        )
        np.testing.assert_allclose(all_stats.at[tag, "trigger6"], row.day6, atol=1.0e-9)
    jobs = sh.Tests(env, tags)
    out.update(adjacent(env, tags))
    check = out["ranges"][out["ranges"]["mode"].eq("matched")]
    np.testing.assert_allclose(
        check.gain_center, all_stats.loc[check.tag, "gain"], atol=1.0e-9
    )
    out.update(stress.fixed_faults(env, jobs, tags, Local))
    out.update(impact.timing(jobs))
    out.update(impact.blocks(jobs, Local))
    other = pf.split("deals", list(dict.fromkeys([*d.OLD, *REFERENCE])))
    known = {k: v for k, v in out["deals"].groupby("tag")}
    known.update(other)
    out["group"] = impact.focus(jobs, known)
    out["prefix"] = sequence.clock_checks(env, list(source.values()))
    out["paired"] = diagnosis.pairs(env, sh.Tests(env, list(source.values())))
    out.update(sequence.cold(env, (*d.OLD, *list(source.values()))))
    intraday = []
    for tag in source.values():
        g = out["nav"][out["nav"].tag.eq(tag)].set_index("day")
        proof = {k: out[k][out[k].tag.eq(tag)] for k in ("orders", "marks")}
        intraday.append(dict(tag=tag, **evidence.intraday(env, g, proof)))
    out["intraday"] = pd.DataFrame(intraday)
    out["unified"] = stress.repricing(env, list(source.values()))
    print("压力及扰动独立规则", len(source), flush=True)
    return out, {
        *packed,
        "each",
        "single_shift",
        "group",
        "neighbors",
        "restarts",
        "unified",
    }
