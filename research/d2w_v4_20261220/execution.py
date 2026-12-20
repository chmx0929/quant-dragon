"""重放各成交口径。分钟行情只在订单后来验证，失败日期配对，路径分叉保留原有持仓。"""

from __future__ import annotations

from itertools import product
from unittest.mock import patch

import numpy as np
import pandas as pd

from research.auction_v4_20261219.fills import SCENES, replay
from research.auction_v4_20261219.risk import diagnostics
from research.board_v4_20261220.accounts import brief, split
from research.ladder_v4_20261220 import comparisons as comp
from research.ladder_v4_20261220 import minutes, orders, reform

from .accounts import PRINCIPAL
from .designs import MAIN, G, R, S, V

BASES = (V, S, "D2", "W")
POLICIES = (*PRINCIPAL,)
MODES = (
    "matched",
    "direct",
    "minute",
    "tick",
    "open",
    "miss",
    "late",
    "adverse",
    "locked",
)


def replay_all(q):
    raw = []
    tickets = []
    depth = []
    cache = {}
    for start, k in product((G, R, MAIN), POLICIES):
        item = q[k]
        a, (b, rule, _) = item
        for mode in MODES:
            if mode in ("matched", "direct", "minute"):
                f, state, error = comp.assess(item, start, mode, mode == "matched")
                more = dict(error=error)
                if mode == "matched":
                    more.update(
                        intraday=state["worst_dd"],
                        mark_dd=state["mark_dd"],
                        exposure=state["days"],
                        bars=state["matched"],
                        day=state["worst_day"],
                        minute=state["worst_hhmm"],
                    )
                summary = list(split(f, k))[-1]
                summary = {key: summary[key] for key in ("n", "w", "win")}
                summary.update(**diagnostics(f), **more)
            else:
                summary = brief(item, start, mode)
            raw.append(dict(start=start, tag=k, mode=mode, **summary))
        for scene in SCENES:
            val, trades = replay(b, start, rule, scene, cache, details=scene == "plain")
            depth.append(
                dict(
                    start=start,
                    tag=k,
                    scene=scene,
                    missed=sum(t["missed"] for t in trades),
                    **val,
                )
            )
            if scene == "plain":
                tickets.extend(dict(start=start, tag=k, **t) for t in trades)
                ref = brief(item, start)
                for name in orders.FIELDS:
                    np.testing.assert_allclose(val[name], ref[name], atol=1e-10)
                assert all(x["extra"] > 0 for x in trades)
    t = pd.DataFrame(tickets)
    with patch.object(reform, "TESTS", POLICIES):
        ev = reform.evidence(q, t)
    return dict(stress=pd.DataFrame(raw), tickets=t, depth=pd.DataFrame(depth), **ev)


def thin(q, depth):
    """在比较的一对方案共同遇到的所有短时盘中穿价日期上枚举。其他日期无需扩充。"""
    cache = {}
    details = []
    summary = []
    chance = []
    fields = list(orders.FIELDS)
    for s, n in product((G, R), (3, 5)):
        branches = {}
        available = {}
        for k in POLICIES:
            leaves, bars = orders.branches(q[k], s, n, cache)
            cal = sorted({it["day"] for it in bars})
            details.extend(dict(tag=k, start=s, span=n, **it) for it in bars)
            available[k] = cal
            assert len(cal) < 19
            ids = np.arange(2 ** len(cal))
            scores = np.full((len(fields), len(ids)), np.nan)
            for plan, val in leaves:
                mask = np.ones(len(ids), bool)
                for day, status in plan.items():
                    mask &= ((ids >> cal.index(day)) & 1) == status
                assert np.isnan(scores[:, mask]).all()
                scores[:, mask] = np.array([val[f] for f in fields])[:, None]
            assert np.isfinite(scores).all()
            for pos, scene in [(0, "plain"), (-1, "three" if n == 3 else "five")]:
                ref = depth[
                    (depth.tag == k) & (depth.start == s) & (depth.scene == scene)
                ]
                assert len(ref) == 1
                np.testing.assert_allclose(
                    ref[fields].iloc[0].to_numpy(float), scores[:, pos], atol=1e-10
                )
            branches[k] = scores
        for tag, base in product(POLICIES, BASES):
            if tag == base:
                continue
            days = sorted(set(available[tag] + available[base]))
            m = len(days)
            assert m <= 21
            ids = np.arange(2**m)
            flags = (ids[None, :] >> np.arange(m)[:, None]) & 1
            count = flags.sum(0)

            def mapped(k):
                ix = np.zeros(len(ids), np.int64)
                for j, d in enumerate(available[k]):
                    ix += flags[days.index(d)] << j
                return branches[k][:, ix]

            a = mapped(tag)
            b = mapped(base)
            rel = (1 + a[0]) / (1 + b[0]) - 1
            safer = a[1] < b[1] - 1e-10
            more = rel > 1e-10
            good = a[4] + 1e-10 >= b[4]
            worst = rel.argmin()
            opts = dict(tag=tag, base=base, span=n, start=s)
            summary.append(
                dict(
                    **opts,
                    dates=m,
                    calendar="|".join(map(str, days)),
                    cases=len(ids),
                    better=more.sum(),
                    safer=safer.sum(),
                    both=(safer & more).sum(),
                    all3=(safer & more & good).sum(),
                    best=rel.max(),
                    worst=rel.min(),
                    worst_days="|".join(
                        str(d) for i, d in enumerate(days) if flags[i, worst]
                    ),
                    max_dd=a[1].max(),
                    min_gain=a[0].min(),
                    max_gain=a[0].max(),
                )
            )
            for rate in (0.0, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0):
                weights = rate**count * (1 - rate) ** (m - count)
                assert abs(weights.sum() - 1) < 1e-10
                chance.append(
                    dict(
                        **opts,
                        p=rate,
                        gain=a[0] @ weights,
                        benchmark=b[0] @ weights,
                        better=more @ weights,
                        all3=(more & safer & good) @ weights,
                    )
                )
    return dict(
        thin=pd.DataFrame(details),
        conditional=pd.DataFrame(summary),
        likelihood=pd.DataFrame(chance),
    )


def run(p, q):
    with minutes.supplement(p) as proof:
        out = replay_all(q)
        out.update(thin(q, out["depth"]))
        out["minute_check"] = proof.coverage()
        out["minute_stored"] = pd.DataFrame(dict(key=sorted(proof.used)))
    return out


def outages(u, q, n=4096):
    """沿用上轮的冲击日期和随机种子，加入同日 D2 和 W 的完整路径。"""
    plans = np.stack([q[k][1][0].p for k in POLICIES])
    rules = np.array([q[k][1][1] for k in POLICIES], float)
    a = u.a
    rows = []
    rng = np.random.default_rng(2026122010)
    for start in (G, R):
        lo = u.days.searchsorted(start)
        width = len(u.days) - lo
        uniform = rng.random((n, width + 2))
        for (p, span), scope in product(
            ((0.01, 1), (0.05, 1), (0.1, 1), (0.05, 3)), (False, True)
        ):
            raw = uniform < 1 - (1 - p) ** (1 / span)
            miss = np.logical_or.reduce(
                [raw[:, 2 - d : width + 2 - d] for d in range(span)]
            )
            z = reform.simulate(
                a.days, a.x.bars, plans, a.cool, a.calm, lo, rules, miss, scope
            )
            assert np.isfinite(z).all()
            for j, tag in enumerate(POLICIES):
                gain, dd, win, trades, carry = z[:, j, :].T
                shock = np.zeros((len(a.days), 3))
                shock[lo:, 0] = miss[0]
                if scope:
                    shock[lo:, 2] = miss[0]
                ref = brief(q[tag], start, shock=shock)
                np.testing.assert_allclose(
                    z[0, j],
                    [ref[f] for f in ("gain", "dd", "win", "n", "held")],
                    atol=1e-10,
                )
                for base in BASES:
                    bench = z[:, POLICIES.index(base)]
                    better = gain > bench[:, 0] + 1e-10
                    safer = dd < bench[:, 1] - 1e-10
                    rel = (1 + gain) / (1 + bench[:, 0]) - 1
                    rows.append(
                        dict(
                            start=start,
                            tag=tag,
                            base=base,
                            p=p,
                            span=span,
                            sell=scope,
                            draws=n,
                            outage=miss.mean(),
                            med=np.median(gain),
                            q05=np.quantile(gain, 0.05),
                            q95=np.quantile(gain, 0.95),
                            win=np.median(win),
                            trades=np.median(trades),
                            dd=np.median(dd),
                            dd95=np.quantile(dd, 0.95),
                            end_held=carry.sum(),
                            mid_relative=np.median(rel),
                            relative_low=np.quantile(rel, 0.05),
                            relative_high=np.quantile(rel, 0.95),
                            better=better.sum(),
                            safer=safer.sum(),
                            both=(better & safer).sum(),
                            all3=(better & safer & (win + 1e-10 >= bench[:, 2])).sum(),
                        )
                    )
    return pd.DataFrame(rows)


def walk_depth(p, lab, q, depth):
    """按实际生效时点重播切换策略。仅在发单之后观察已发生的穿价分钟数。"""
    from .accounts import SWITCH, calendar
    from .accounts import replay as book

    rows = []
    threshold = (("three", 3), ("five", 5), ("eight", 8), ("five_full", 5))
    with minutes.supplement(p) as proof:
        for scene, n in threshold:

            def allow(a, day, sid, price, buy, opening):
                if opening:
                    return True
                values = proof.get(f"{a.x.stocks[abs(sid)]}_{day}")
                if values is None:
                    return scene != "five_full"
                hits = (
                    np.sum(values[:, 3] < price)
                    if buy
                    else np.sum(values[:, 2] > price)
                )
                assert hits > 0
                return hits >= n

            for k in (*POLICIES, *SWITCH):
                source = calendar(q, SWITCH.get(k, (k, k, k)))
                f = book(lab, source, allow=allow)
                segments = list(split(f, k))
                rows.extend(dict(scene=scene, **r) for r in segments)
                if k in POLICIES:
                    result = depth[
                        (depth.start == G) & (depth.tag == k) & (depth.scene == scene)
                    ]
                    assert len(result) == 1
                    np.testing.assert_allclose(
                        [segments[-1][k] for k in orders.FIELDS],
                        result[list(orders.FIELDS)].to_numpy(float)[0],
                        atol=1e-10,
                    )
    return pd.DataFrame(rows)
