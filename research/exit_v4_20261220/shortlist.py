"""复算小参数组及早腾仓组。另在两侧同次买入时冻结提前腾出的一侧，直到另一侧也平仓。"""

from __future__ import annotations

from collections import defaultdict
from functools import lru_cache

import numpy as np
import pandas as pd

from . import accounts as ac
from . import audit, simple, sprint, suite
from . import design as d
from . import engine as e


@lru_cache(None)
def extra():
    p = simple.policies(suite.table("small", "simple"))
    q = sprint.policies(suite.table("quick", "sprint"))
    assert not p.keys() & q.keys()
    return {**p, **q}


def extend(env):
    env.policy.update(extra())
    return env


def freeze(env, tag, mode="matched"):
    t = env.t
    s = int(t.day.searchsorted(ac.START))
    ev = e.blank(t), e.blank(t)
    slow = 0 if "_KK_" in tag else 1
    if not tag.split("_")[2].isnumeric():
        p = env.policy[tag]
        assert not isinstance(p, dict)
        slow = int(p.right.life > p.left.life)
    i = 0
    steps = []
    while True:
        g, st, x, y = env.pair(tag, ac.START, mode, ev)
        a, b = (x, y) if slow == 1 else (y, x)
        while i + 1 < len(g):
            # 快侧先完整卖出，且慢侧当前持有的那一笔也曾被快侧同日买入。
            if a[i, 6] and b[i, 5] and a[int(b[i, 24]) - s, 7]:
                steps.append(
                    dict(
                        tag=tag,
                        mode=mode,
                        signal=t.day[s + i],
                        day=t.day[s + i + 1],
                        pair_buy=t.day[int(b[i, 24])],
                        would_fill=int(a[i + 1, 7]),
                        symbol=env.a.names[t.code[s + i]],
                    )
                )
                ev[1 - slow][s + i + 1, 0] = -1
                i += 1
                break
            i += 1
        else:
            break
    base = env.pair(tag, ac.START, mode)[1]
    return dict(
        tag=tag,
        mode=mode,
        fast=int(1 - slow),
        cancelled=len(steps),
        potential=sum(row["would_fill"] for row in steps),
        free_gain=base["gain"],
        free_dd=base["dd"],
        free_n=base["n"],
        free_sr=base["sharpe"],
        **st,
    ), steps


def verify_select(env, tag, stats):
    if tag.startswith("L_") and tag.endswith("_reg"):
        a = tag.split("_")
        data = suite.table("small", "simple")
        z = data[
            (data.family == a[1])
            & (data.window == "reg")
            & (data.kind == a[2])
            & (data.metric == "smooth")
        ]
    elif (
        tag.startswith("F_")
        and not tag.split("_")[2].isnumeric()
        and not tag.endswith("_walk")
    ):
        k, f, group = tag.split("_", 2)
        data = suite.table("quick", "sprint")
        z = data[(data.family == f) & (data.kind == group) & (data.window == "reg")]
    else:
        return
    cols = "gain dd win n sharpe".split()
    assert len(z) == 1
    np.testing.assert_allclose(
        z.iloc[0][cols].to_numpy(float),
        [stats[k] for k in cols],
        atol=1.0e-9,
        rtol=1.0e-10,
    )


def run(env):
    extend(env)
    records = []
    details = defaultdict(list)
    curves = []
    ratios = []
    summary = []
    log = []
    stops = []
    rules = []
    bank = extra()
    prior = ac.early_env()
    extend(prior)
    memo = {}
    for j, (tag, p) in enumerate(bank.items()):
        if j % 40 == 0:
            print("额外对照", j, len(bank), flush=True)
        rules.extend(d.encode(p, tag))
        ref = tuple(p.items()) if isinstance(p, dict) else p
        if ref in memo:
            original = memo[ref]
            records.extend([{**r, "tag": tag} for r in records if r["tag"] == original])
            ratios.extend([{**r, "tag": tag} for r in ratios if r["tag"] == original])
            curves.append(
                next(y for y in curves if y.tag.iloc[0] == original).assign(tag=tag)
            )
            for key, a in details.items():
                a.append(
                    next(y for y in a if len(y) and y.tag.iloc[0] == original).assign(
                        tag=tag
                    )
                )
            stats = {**next(y for y in summary if y["tag"] == original), "tag": tag}
            verify_select(env, tag, stats)
            summary.append(stats)
        else:
            memo[ref] = tag
            for start in (
                (ac.START, ac.RECENT)
                if isinstance(p, dict)
                else (ac.START, ac.RECENT, ac.MAIN, ac.EARLY)
            ):
                obj = prior if start == ac.EARLY else env
                modes = (
                    (
                        "matched",
                        "direct",
                        "five",
                        "joint",
                        "late",
                        "lateAll",
                        "onecent",
                        "floor",
                        "adverse",
                        "joint_late",
                    )
                    if start == ac.START
                    else (
                        ("matched", "joint", "late")
                        if start == ac.RECENT
                        else ("matched", "direct")
                    )
                )
                for mode in modes:
                    g, annual, risk = ac.year_set(
                        obj, tag, start, mode, mode == "matched" and start != ac.EARLY
                    )
                    records.extend(annual)
                    ratios.extend(risk)
                    if start != ac.START or mode != "matched":
                        continue
                    curves.append(ac.daily(g, tag))
                    full = audit.validate(env, p)
                    stats = ac.diagnostics(tag, g, full)
                    verify_select(env, tag, stats)
                    summary.append(stats)
                    ac.save_part(details, full, tag, env)
        if tag.startswith("F_") and not isinstance(p, dict):
            for mode in ("matched", "joint", "late"):
                r, series = freeze(env, tag, mode)
                log.append(r)
                stops.extend(series)
    out = dict(
        annual=pd.DataFrame(records),
        risk=pd.DataFrame(ratios),
        nav=pd.concat(curves, ignore_index=True),
        overview=pd.DataFrame(summary),
        free=pd.DataFrame(log),
        blocked=pd.DataFrame(stops),
        policy=pd.DataFrame(rules),
    )
    out.update({k: pd.concat(v, ignore_index=True) for k, v in details.items()})
    assert not out["annual"].duplicated(["tag", "origin", "mode", "year"]).any()
    assert out["deals"].groupby(["tag", "buy"]).size().max() == 1
    return out, {"annual", "nav", "risk", "blocked", *details}
