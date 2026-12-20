"""固定其他约束，检验实际换股相对拒绝和随机放行是否有辨别力。"""

from __future__ import annotations

from dataclasses import replace
from itertools import combinations
from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from . import catalog, challenge, effects, inputs, stress
from . import engine as e
from . import rules as r
from .inputs import DIRECT, FIRST

TRIALS = 16384
SEED = 12020919
METRICS = ("gain", "dd", "win", "sharpe")


@njit(cache=True, parallel=True)
def simulate(t, signals, arms, weights, index, lo, mode, lag, ev, ids, allow, col):
    out = np.empty((len(allow), e.NSTAT))
    d = np.zeros((0, 0))
    b = np.zeros((0, 0, 0))
    changes = np.empty(0)
    for j in prange(len(allow)):
        q = signals[2].copy()
        for x, i in enumerate(ids):
            q[i, col] = 2.01 if allow[j, x] else -2.01
        feed = inputs.Feed(t, signals[0], signals[1], q, signals[3], signals[4])
        e.trade(
            feed,
            arms,
            weights,
            index,
            lo,
            len(t.day),
            mode,
            lag,
            ev,
            out[j],
            d,
            b,
            b,
            changes,
        )
    return out


def prototype(policy):
    if not isinstance(policy, dict):
        assert policy.funds.method == 8
        return policy
    item = policy[min(policy)]
    assert all(
        p.left == item.left and p.right == item.right and p.funds.method == 0
        for p in policy.values()
    )
    return item


def force(data, policy, ids, on):
    q = data.feed.q.copy()
    q[ids, prototype(policy).left.quality] = np.where(on, 2.01, -2.01)
    return replace(data, feed=data.feed._replace(q=q))


def enabled(data, tag, plan, disabled, start, mode):
    rule = prototype(plan)
    p = rule.left
    assert p.style == 4 and p.feasible == 1 and p.parallel == 100 and p.share == 100
    assert p.market == 5 and p.quality in (3, 7) and p.filter == 0
    assert rule.right.filter == 0 and rule.right.style == 0
    orig = e.run(data, plan, start, mode)
    neg = e.run(data, disabled, start, mode)
    lo = data.lo(start)
    ids = np.flatnonzero((data.days >= start) & (data.t.code >= 0))
    keys = orig[1].swap_orders.to_numpy()[ids - lo] > 0
    assert keys.sum() == orig[0].switched
    w = dict(tag=tag, origin=start, mode=mode)
    none = force(data, plan, ids, False)
    reject = e.run(none, plan, start, mode)
    rep = e.run(force(data, plan, ids, keys), plan, start, mode)
    all_ = e.run(force(data, plan, ids, True), plan, start, mode)
    # 仅改对比开关，不改任何委托、子账户和持仓的其他决策。
    for expected, actual in ((orig, rep), (neg, reject)):
        for x in (0, 1):
            np.testing.assert_allclose(actual[x], expected[x], atol=1e-10)
        np.testing.assert_allclose(
            actual[2][:, :, :8], expected[2][:, :, :8], atol=1e-10
        )
        np.testing.assert_allclose(
            actual[3][:, :, :29], expected[3][:, :, :29], atol=1e-10
        )
    base = [
        dict(**w, rule=k, **s[0].to_dict())
        for k, s in (("normal", orig), ("never", reject), ("always", all_))
    ]
    probes = []
    for kind, src, ver in (("original", data, orig), ("isolated", none, reject)):
        reference = effects.attr(src, ver)
        path = ver[1]
        status = ver[3]
        for i in ids:
            if i + 1 >= len(data.days):
                continue
            ix = i - lo
            lots = status[ix, :2]
            holding = np.flatnonzero(lots[:, 3] > 0)
            if len(holding) != 1:
                continue
            v = lots[holding[0]]
            s = int(v[0]) - 1
            if (
                i - s < p.start
                or data.t.code[s] == data.t.code[i]
                or data.t.budget[0, p.arm, i] <= 0
                or v[31] < p.surround - 1e-9
            ):
                continue
            chosen = path.swap_orders.iloc[ix] > 0
            alt = e.run(force(src, plan, i, not chosen), plan, start, mode)
            if chosen == (alt[1].swap_orders.iloc[ix] > 0):
                continue
            np.testing.assert_array_equal(alt[1].iloc[:ix], path.iloc[:ix])
            np.testing.assert_array_equal(
                alt[1].nav.iloc[: ix + 1], path.nav.iloc[: ix + 1]
            )
            yes, no = (ver, alt) if chosen else (alt, ver)
            a = reference - effects.attr(src, alt)
            if not chosen:
                a = -a
            gain = np.log1p(yes[0].gain) - np.log1p(no[0].gain)
            assert abs(a.sum() - gain) < 1e-9
            qualify = data.feed.q[i, p.quality] * 100
            triggered = qualify >= p.hurdle - 1e-9 and qualify - v[29] >= p.edge - 1e-9
            if kind == "original":
                assert bool(chosen) == bool(triggered)
            probes.append(
                dict(
                    **w,
                    kind=kind,
                    signal=data.days[i],
                    day=data.days[i + 1],
                    symbol=data.names[data.t.code[i]],
                    held=data.days[s],
                    old=data.names[data.t.code[s]],
                    age=i - s,
                    strength=v[29],
                    q=qualify,
                    m=v[31],
                    passed=triggered,
                    filled=yes[1].swap_buys.iloc[ix + 1],
                    whole=gain,
                    old_stock=a[s].sum(),
                    new_stock=a[i].sum(),
                    chain=a.sum() - a[s].sum() - a[i].sum(),
                    dd=yes[0].dd - no[0].dd,
                    win=yes[0].win - no[0].win,
                    sharpe=yes[0].sharpe - no[0].sharpe,
                    on=yes[0].gain,
                    off=no[0].gain,
                )
            )
    assert (
        sum(x["passed"] for x in probes if x["kind"] == "original") == orig[0].switched
    )
    return base, probes, ids, keys, orig[0], all_[0], reject[0]


def describe(output, observed, tag, start, mode, rate):
    flags = output[:, e.FIELDS.index("switched")] == observed.switched
    real = output[:, e.FIELDS.index("switch_buys")] == observed.switch_buys
    for kind, use in (
        ("free", np.ones(len(output), bool)),
        ("orders", flags),
        ("filled", flags & real),
    ):
        if not use.any():
            continue
        part = output[use]
        wins = np.ones(len(part), bool)
        for metric in METRICS:
            d = part[:, e.FIELDS.index(metric)]
            z = observed[metric]
            sign = -1 if metric == "dd" else 1
            at_least = (d - z) * sign >= -1e-9
            wins &= at_least
        for metric in METRICS:
            d = part[:, e.FIELDS.index(metric)]
            z = observed[metric]
            sign = -1 if metric == "dd" else 1
            q = np.quantile(d, [0, 0.05, 0.5, 0.95, 1])
            yield dict(
                tag=tag,
                origin=start,
                mode=mode,
                rate=rate,
                match=kind,
                metric=metric,
                observed=z,
                all_trials=len(output),
                n=len(d),
                orders=part[:, 13].mean(),
                filled=part[:, 14].mean(),
                better=((d - z) * sign > 1e-9).mean(),
                ties=(abs(d - z) <= 1e-9).mean(),
                at_least=((d - z) * sign >= -1e-9).mean(),
                all_four=wins.mean(),
                low=q[0],
                p05=q[1],
                median=q[2],
                p95=q[3],
                high=q[4],
            )


def run(data, old):
    inputs.check()
    t = monotonic()
    keys = {**catalog.from_archive(("H10", "H0")), **challenge.focus()}
    models = (("H10", "H0"), ("U80", "U80_hold"))
    base = []
    probes = []
    table = []
    pairs = []
    for start, end, mode in (
        (20110101, 20170101, "matched"),
        (20170101, 20230101, "matched"),
        (FIRST, 0, "matched"),
        (FIRST, 0, "joint_late"),
        (DIRECT, 0, "matched"),
    ):
        sample = old if start == 20110101 else data
        study = sample.trim(end) if end else sample
        for tag, ref in models:
            p = keys[tag]
            bas, states, ids, decisions, actual, always, never = enabled(
                study, tag, p, keys[ref], start, mode
            )
            probes.extend(states)
            base.extend(bas)
            rng = np.random.default_rng(SEED + start)
            draws = rng.random((TRIALS, len(ids)))
            left, right, funds, index = r.book(study.t, p)
            args = (
                study.t,
                study.feed[1:],
                np.stack([left, right], axis=1),
                funds,
                index,
                study.lo(start),
                *e.mode_arg(mode),
                e.faults(study.t),
                ids,
            )
            trial = np.array(
                [decisions, np.ones_like(decisions), np.zeros_like(decisions)]
            )
            tmp = simulate(*args, trial, p.left.quality)
            np.testing.assert_allclose(
                tmp, np.array([actual, always, never]), atol=1e-10
            )
            for rate in (5, 15, 50):
                sim = simulate(*args, draws < rate * 0.01, p.left.quality)
                table += list(describe(sim, actual, tag, start, mode, rate))
            if start == FIRST and mode == "matched" and tag == "U80":
                np.testing.assert_array_equal(ids, stress.signals(data))
                ij = np.array(list(combinations(range(len(ids)), 2)))
                flags = np.zeros((len(ij), len(ids)), bool)
                flags[np.arange(len(flags))[:, None], ij] = True
                sim = simulate(*args, flags, p.left.quality)
                original = (flags == decisions).all(axis=1)
                assert original.sum() == 1
                np.testing.assert_allclose(sim[original][0], actual, atol=1e-10)
                table += list(describe(sim, actual, tag, start, mode, -1))
                pairs = pd.DataFrame(sim, columns=e.FIELDS).assign(
                    first=data.days[ids[ij[:, 0]]],
                    second=data.days[ids[ij[:, 1]]],
                    original=original,
                )
            print(
                "单日决策",
                tag,
                start,
                mode,
                len(states),
                round(monotonic() - t, 1),
                flush=True,
            )
    frame = pd.DataFrame(probes)
    result = []
    for cols, v in frame.groupby(
        ["tag", "origin", "mode", "kind", "passed"], sort=False
    ):
        part = v.whole
        result.append(
            dict(
                zip(["tag", "origin", "mode", "kind", "passed"], cols, strict=True),
                count=len(v),
                buys=v.filled.sum(),
                helped=(part > 1e-9).sum(),
                hurt=(part < -1e-9).sum(),
                flat=(abs(part) <= 1e-9).sum(),
                mean=part.mean(),
                median=part.median(),
                worst=part.min(),
                best=part.max(),
                trimmed=(part.sum() - part.max()) / (len(part) - 1)
                if len(part) > 1
                else np.nan,
            )
        )
    return dict(
        fixed=pd.DataFrame(base),
        opportunities=frame,
        summary=pd.DataFrame(result),
        null=pd.DataFrame(table),
        pairs=pairs,
    )
