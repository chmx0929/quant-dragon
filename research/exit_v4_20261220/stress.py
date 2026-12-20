"""分钟证据、联合压力、分份延卖、独立故障和简化委托反证。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import metrics
from research.multi_v4_20261220.rules import SCENES

from . import accounts as ac
from . import design as d
from . import engine as e
from . import evidence as ev
from . import readouts as ro
from . import shocks as sh


def same(env, policy, mode, kind):
    """只在信号晚两边都已决定申报时统一报价。绝不根据两边次日成交去改价。"""
    t = env.t
    lo = int(t.day.searchsorted(ac.START))
    left, right, ix, w = d.clocks(t, policy)
    arms = [np.ascontiguousarray(book[ix.clip(0)]) for book in (left, right)]
    ids = np.arange(len(t.day), dtype=np.int32)
    start = 0
    blank = e.blank(t)
    moved = 0
    while True:
        x, y = e.linked(
            t, *arms, ids, lo, len(t.day), *d.scene(mode), blank, blank, env.tr
        )
        eligible = np.flatnonzero((x[:, 6] > 0) & (y[:, 6] > 0)) + lo
        at = eligible[eligible >= start]
        cols = 1 + t.leg[at]
        a, b = [u[at, cols] for u in arms]
        j = np.flatnonzero(a != b)
        if not len(j) or kind == "own":
            break
        k = j[0]
        val = max(a[k], b[k]) if kind == "strict" else min(a[k], b[k])
        for z in arms:
            z[at[k], cols[k]] = val
        start = int(at[k] + 1)
        moved += 1
    g, stat = e.combine(t.day[lo:], x, y, w[lo:])
    e.validate(g, x, y)
    if kind != "own":
        assert np.all(
            x[x[:, 7] * y[:, 7] > 0, 34:36] == y[x[:, 7] * y[:, 7] > 0, 34:36]
        )
    return dict(
        kind=kind,
        changes=moved,
        shared=int(g.both.sum()),
        **dict(zip(ac.reports.po.FIELDS, stat, strict=True)),
    )


def repricing(env, tags):
    out = []
    for tag in tags:
        if tag not in env.policy:
            continue
        for mode in ("matched", "joint"):
            for kind in ("own", "strict", "loose"):
                out.append(
                    dict(tag=tag, mode=mode, **same(env, env.policy[tag], mode, kind))
                )
    return pd.DataFrame(out)


def prior_pressure(env, tag, delay=True):
    """保留旧版逐只持仓和补充仓。只在本次独立进程的测试域内把成交定价绑定到联合压力。"""
    from unittest.mock import patch

    from research.multi_v4_20261220 import audit as old
    from research.multi_v4_20261220 import blend

    before = old.price

    def joint_price(a, day, i, c, q, buy, adjust, mode, fail):
        return before(a, day, i, c, q, buy, adjust, "joint", fail)

    def simulate(key):
        with patch.object(old, "price", joint_price):
            g, details = old.slow(
                env.a, env.q[key], ac.START, "late" if delay else "matched"
            )
        return blend.pack(env.a, g, details)

    if tag != "Original":
        return simulate(tag).path
    x, y = simulate("S2"), simulate("K")
    lo = env.t.day.searchsorted(ac.START)
    for a, b in ((x, y), (y, x)):
        j = np.flatnonzero(a.actual)
        assert not b.positions[j, env.t.code[lo + j]].any()
    return blend.combine(x, y, 0.5, True)[0]


def fixed_faults(env, jobs, tags, source=ro):
    records = []
    witness = []
    for tag in tags:
        rule = env.policy.get(tag)
        modes = (*SCENES, "joint_late")
        for mode in modes:
            if mode == "joint_late":
                g = env.pair(tag, mode=mode)[0] if rule else prior_pressure(env, tag)
            else:
                g = env.view(tag, mode=mode)
            if not rule and mode == "joint":
                old = prior_pressure(env, tag, False)
                fields = [
                    "nav",
                    "used",
                    "release",
                    "cash",
                    "bought",
                    "sold",
                    "won",
                    "held",
                ]
                np.testing.assert_allclose(old[fields], g[fields], atol=1.0e-9)
            v = metrics.measure(g)
            records.append(dict(tag=tag, mode=mode, **v))
            if mode in ("matched", "joint", "late"):
                events = jobs.empty(1)
                scores = jobs.many(tag, events, mode=mode)
                np.testing.assert_allclose(
                    scores[0], [v[k] for k in sh.FIELDS], atol=1.0e-9
                )
            if mode == "matched":
                cols = ["gain", "dd", "win", "sharpe", "n", "vol"]
                np.testing.assert_allclose(
                    source.overview().loc[tag, cols].to_numpy(float),
                    [v[k] for k in cols],
                    atol=1.0e-9,
                    rtol=1.0e-10,
                )
        if not rule:
            continue
        for defect, label in ((1, "early_slice"), (2, "residual"), (3, "all_due")):
            shock = e.blank(env.t)
            shock[:, 2] = defect
            g, z = env.inspect(tag, ev=shock)
            v = metrics.measure(g)
            if defect == 3:
                prior = next(
                    m for m in records if m["tag"] == tag and m["mode"] == "late"
                )
                for col in ("gain", "dd", "vol", "win", "n", "w", "sharpe"):
                    np.testing.assert_allclose(v[col], prior[col], atol=1.0e-10)
            witness.append(
                dict(tag=tag, mode=label, rejections=int(z["orders"].fail.sum()), **v)
            )
    return dict(scenes=pd.DataFrame(records), tranches=pd.DataFrame(witness))


def run(env):
    ro.attach(env)
    return test(env, ro.ALL, ro)


def test(env, tags, source):
    jobs = sh.Tests(env, tags)
    ledger = source.split("nav", tags)
    tickets = source.split("orders", tags)
    path = source.split("marks", tags)
    timed = []
    counters = []
    for tag in tags:
        day = ledger[tag].set_index("day")
        proof = dict(orders=tickets[tag], marks=path[tag])
        timed.append(dict(tag=tag, **ev.intraday(env, day, proof)))
        counters.extend(dict(tag=tag, **row) for row in ev.depth(proof))
    print("入场、分批卖单、余仓分钟序列复核通过", len(tags), flush=True)
    out = dict(
        intraday=pd.DataFrame(timed),
        depth=pd.DataFrame(counters),
        proxy=ev.proxy_table(env, tags),
    )
    out.update(fixed_faults(env, jobs, tags, source))
    out["unified"] = repricing(env, tags)
    print("成交估值与整笔、分份延卖复核通过", flush=True)
    out.update(sh.monte(jobs, tags))
    return out, {"relative", "unified"}
