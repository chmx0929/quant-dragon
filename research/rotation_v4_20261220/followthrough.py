"""在同一调拨路径辨别主动换股、卖出时机和错单对以后机会的影响。"""

from __future__ import annotations

from itertools import combinations

import numpy as np
import pandas as pd

from . import capital, challenge, effects, graded, linkage, storage, stress, timing
from . import engine as e
from . import rules as r
from .inputs import DIRECT, FIRST


def individual(data, k, plan):
    orig = e.run(data, plan)
    base = effects.attr(data, orig)
    rows = []
    ids = np.flatnonzero(orig[1].swap_orders.to_numpy()) + data.lo()
    col = timing.prototype(plan).left.quality
    for i in ids:
        day = data.days[i + 1]
        for name in (
            "cancel_buy",
            "cancel_sell",
            "miss_both",
            "disable",
            "minus1",
            "minus5",
            "minus10",
        ):
            ev = e.faults(data.t)
            src = data
            if name == "disable":
                src = timing.force(data, plan, i, False)
            elif name.startswith("minus"):
                from dataclasses import replace

                a = data.feed.q.copy()
                a[i, col] -= int(name[5:]) * 0.01
                src = replace(data, feed=data.feed._replace(q=a))
            else:
                if name in ("cancel_buy", "miss_both"):
                    ev[i, 7] = 1
                if name in ("cancel_sell", "miss_both"):
                    ev[i + 1, 1] = -1
            y = e.run(src, plan, shock=ev)
            np.testing.assert_array_equal(
                y[1].nav.loc[: data.days[i]], orig[1].nav.loc[: data.days[i]]
            )
            gap = base - effects.attr(data, y)
            rows.append(
                dict(
                    tag=k,
                    signal=data.days[i],
                    day=day,
                    symbol=data.names[data.t.code[i]],
                    kind=name,
                    swapped=int(y[1].loc[day, "swap_buys"]),
                    diff=gap.sum(),
                    new=gap[i].sum(),
                    old=gap[:i].sum(),
                    later=gap[i + 1 :].sum(),
                    **y[0][stress.CUT].to_dict(),
                )
            )
    return rows


def run(data):
    models = graded.models(data)
    # 此对照只禁止快侧候选替换，用当前同一调拨和同一慢侧报价，不参与寻参。
    hold = capital.daily(
        data, challenge.focus()["U80_hold"], capital.funds(data, [(1, 40, 35)])[0]
    )
    cases = {"L35": models["L35_hold"], "L35_U": hold}
    grants = []
    checks = []
    summary = []
    pairs = []
    actions = []
    s0 = []
    s1 = []
    joint = []
    entire = []
    sources = storage.get("timing", "opportunities")
    for k, ref in cases.items():
        p = models[k]
        for start, mode in [
            (FIRST, "matched"),
            (FIRST, "joint_late"),
            (DIRECT, "matched"),
        ]:
            fixed, trial, ids, decisions, normal, all_, none = timing.enabled(
                data, k, p, ref, start, mode
            )
            prior = "H10" if k == "L35" else "U80"
            x = sources[
                (sources.origin == start)
                & (sources.tag == prior)
                & (sources["mode"] == mode)
            ]
            cols = "kind signal held symbol passed filled".split()
            pd.testing.assert_frame_equal(
                x[cols].reset_index(drop=True),
                pd.DataFrame(trial)[cols],
                check_dtype=False,
            )
            grants.extend(fixed)
            checks.extend(trial)
            left, right, money, index = r.book(data.t, p)
            args = (
                data.t,
                data.feed[1:],
                np.stack([left, right], axis=1),
                money,
                index,
                data.lo(start),
                *e.mode_arg(mode),
                e.faults(data.t),
                ids,
            )
            col = timing.prototype(p).left.quality
            benchmark = timing.simulate(
                *args, np.array([decisions, decisions | True, decisions & False]), col
            )
            np.testing.assert_allclose(
                benchmark, np.array([normal, all_, none]), atol=1e-10
            )
            rate = 15 if k == "L35" else 5
            allow = (
                np.random.default_rng(timing.SEED + start).random(
                    (timing.TRIALS, len(ids))
                )
                < rate * 0.01
            )
            draws = timing.simulate(*args, allow, col)
            summary.extend(timing.describe(draws, normal, k, start, mode, rate))
            if start == FIRST and mode == "matched" and k == "L35_U":
                ix = np.array(list(combinations(range(len(ids)), 2)))
                flags = np.zeros((len(ix), len(ids)), bool)
                flags[np.arange(len(flags))[:, None], ix] = True
                z = timing.simulate(*args, flags, col)
                summary.extend(timing.describe(z, normal, k, start, mode, -1))
                pairs = pd.DataFrame(z, columns=e.FIELDS).assign(
                    first=data.days[ids[ix[:, 0]]],
                    second=data.days[ids[ix[:, 1]]],
                    original=(flags == decisions).all(axis=1),
                )
        print("换股反证", k, flush=True)
    for k in ("C25", "L30", "L35", "L35_part", "L35_U"):
        p = models[k]
        a, d, v = linkage.apportion(data, k, p)
        s0.append(a)
        s1.extend(d)
        when = np.array([data.lo(item["signal"]) for item in d if item["original"]])
        joint.extend(linkage.combined(data, k, p, when))
        if k in cases:
            actions.extend(individual(data, k, p))
        for mode in (
            "matched",
            "direct",
            "joint",
            "joint_late",
            "hard",
            "headlines",
            "headlines_joint_late",
        ):
            values = []
            cmd = mode
            if mode.startswith("headlines"):
                _, cmd, ev = next(x for x in stress.events(data) if x[0] == mode)
            else:
                ev = e.faults(data.t)
            for flag in ("normal", "no_buy", "no_fast"):
                mask = ev.copy()
                if flag == "no_buy":
                    mask[:, 3] = 1
                src = (
                    timing.force(data, p, stress.signals(data), False)
                    if flag == "no_fast"
                    else data
                )
                y = e.run(src, p, mode=cmd, shock=mask)[0]
                values.append(np.log1p(y.gain))
                entire.append(
                    dict(
                        tag=k,
                        mode=mode,
                        rule=flag,
                        delta=values[0] - values[-1],
                        **y[stress.CUT].to_dict(),
                    )
                )
    return dict(
        fixed=pd.DataFrame(grants),
        opportunities=pd.DataFrame(checks),
        null=pd.DataFrame(summary),
        pairs=pairs,
        events=pd.DataFrame(actions),
        summary=pd.DataFrame(s0),
        dates=pd.DataFrame(s1),
        joint=pd.DataFrame(joint),
        comparison=pd.DataFrame(entire),
    )
