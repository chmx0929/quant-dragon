"""用原报价交叉短侧先清、长侧动态退出与部分减仓。"""

from __future__ import annotations

from itertools import product
from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from research.duo_v4_20261220 import portfolio as po
from research.multi_v4_20261220.timing import short

from . import accounts as ac
from . import audit, simple, suite
from . import compact as co
from . import design as d
from . import engine as e

PIN = "46354f2ebe8b1411ea9cf11f019a6c158df6c7e286a0ec0db47e01803cde0574"
VARIANTS = {
    "base": {},
    "third": dict(first=33, day1=2, time_lift=1),
    "half": dict(first=50, day1=2, time_lift=1),
    "profit": dict(first=50, win1=5),
    "atr33": dict(first=33, win1=1, loss1=1, scaled=1, stop=2),
    "atr50": dict(first=50, win1=1, loss1=1, scaled=1, stop=2),
    "drift": dict(start=4, lookback=3, clock=2, clock_lift=1),
    "driftHalf": dict(
        start=4, lookback=3, clock=2, clock_lift=1, first=50, day1=2, time_lift=1
    ),
    "driftAtr": dict(
        start=4,
        lookback=3,
        clock=2,
        clock_lift=1,
        first=50,
        win1=1,
        loss1=1,
        scaled=1,
        stop=2,
    ),
}
META = tuple(product(VARIANTS, range(5, 9), range(1, 5), simple.LEVELS))


def fixed(key, method, slow, quick, share):
    p = d.baseline(key)
    if key == "KK":
        return d.Pair(
            p.left._replace(life=slow, **VARIANTS[method]),
            p.right._replace(life=quick),
            50,
            -share,
        )
    return d.Pair(
        p.left._replace(life=quick),
        p.right._replace(life=slow, **VARIANTS[method]),
        50,
        share,
    )


@njit(cache=True)
def activity(t, g, z, lo, model, side):
    amount = at6 = 0.0
    piece = weight = 0.0
    for i in range(len(g)):
        if z[i, 7]:
            weight = z[i, 10] * g[i, 13 + side] / g[i - 1, 0]
            piece = 0.0
        if z[i, 24] and t.leg[int(z[i, 24]) - 1] == 0:
            if i + lo - int(z[i, 24]) + 1 == 6:
                if z[i, 28]:
                    piece += model[13] / 100.0
                if z[i, 30]:
                    piece += 1.0 - model[13] / 100.0
            if z[i, 3]:
                amount += weight
                at6 += weight * piece
    return amount, at6


@njit(cache=True, parallel=True)
def clock_share(t, lo, tr, book, keys, w):
    out = np.zeros(len(keys))
    shock = np.zeros((len(t.day), 4), np.int32)
    for j in prange(len(out)):
        a, b, k = keys[j]
        x, y = e.linked(
            t,
            book[a : a + 1],
            book[b : b + 1],
            np.zeros(1, np.int32),
            lo,
            len(t.day),
            0,
            0,
            shock,
            shock,
            tr,
        )
        g, _ = po.assemble(x, y, w[k, lo:], True)
        ca, ta = activity(t, g, x, lo, book[a], 0)
        cb, tb = activity(t, g, y, lo, book[b], 1)
        out[j] = (ta + tb) / max(1.0e-12, ca + cb)
    return out


def select(t, key, name, start, stop):
    z = short(t, t.day.searchsorted(stop), physical=True) if stop else t
    lo = z.day.searchsorted(start)
    pairs = [fixed(key, *v) for v in META]
    stats, raw, ok, days, ref = simple.scenarios(
        z, lo, pairs + [d.baseline(key)], start >= 20180101
    )
    y = stats[:, :-1, :]
    six = clock_share(z, lo, d.atr(z), *co.packs(z, pairs))
    v = raw[:-1].reshape((len(VARIANTS), 4, 4, 3))
    score = []
    for k, i, j, x in np.ndindex(v.shape):
        group = [v[k, i, j, x]]
        for delta in (-1, 1):
            if 0 <= i + delta < 4:
                group.append(v[k, i + delta, j, x])
            if 0 <= j + delta < 4:
                group.append(v[k, i, j + delta, x])
            if 0 <= x + delta < 3:
                group.append(v[k, i, j, x + delta])
        score.append(np.mean(group))
    frame = pd.DataFrame(META, columns=["style", "slow", "quick", "level"])
    frame = frame.assign(
        idx=np.arange(len(pairs)),
        family=key,
        window=name,
        first=z.day[lo],
        last=z.day[-1],
        valid=ok[:-1],
        concentration=six,
        raw=raw[:-1],
        smooth=score,
    )
    for i, k in enumerate(co.FIELDS):
        frame[k] = y[0, :, i]
    for i, k in enumerate(simple.SCOPES):
        frame[k + "_score"] = y[i, :, 0] - stats[i, ref, 0]
    frame["after"] = y[-1, :, 1]
    frame["after_sr"] = y[-1, :, 5]
    frame["after_dd"] = y[-1, :, 2]
    masks = dict(
        best=ok[:-1],
        limited=(six <= 0.35) & (frame.top3 <= 0.30),
        nosix=frame.slow != 6,
        carry=frame.slow == 6,
        whole=frame["style"].isin(["base", "drift"]),
        partial=~frame["style"].isin(["base", "drift"]),
    )
    records = []
    for label, mask in masks.items():
        valid = frame[ok[:-1] & mask]
        for metric in ("smooth", "raw"):
            chosen = (
                int(valid[metric].idxmax())
                if len(valid)
                else META.index(("drift", 7, 2, 25))
            )
            records.append(
                dict(
                    kind=label,
                    metric=metric,
                    eligible=len(valid),
                    fallback=int(not len(valid)),
                    **frame.iloc[chosen].to_dict(),
                )
            )
    return records, frame


def policies(data):
    bank = {}
    z = data[data.metric == "smooth"].set_index(["family", "window", "kind"])
    for key in d.FAMILY:
        for style, slow in (
            ("base", 6),
            ("atr33", 6),
            ("atr50", 6),
            ("drift", 7),
            ("driftHalf", 7),
            ("driftAtr", 7),
        ):
            for level in simple.LEVELS:
                bank[f"B_{key}_{style}_{level}"] = fixed(key, style, slow, 2, level)
        for kind in ("best", "limited", "nosix", "carry", "whole", "partial"):
            for method, schedule in simple.bounds()[1].items():
                bank[f"BR_{key}_{kind}_{method}"] = {
                    day: fixed(key, *META[int(z.at[(key, win, kind), "idx"])])
                    for win, day in schedule.items()
                }
            for section in ("reg", "long", "early"):
                bank[f"BL_{key}_{kind}_{section}"] = fixed(
                    key, *META[int(z.at[(key, section, kind), "idx"])]
                )
    return bank


def attach(env):
    from . import shortlist

    shortlist.extend(env)
    env.policy.update(policies(suite.table("picked", "bridge")))
    return env


def run(env):
    d.verify("BRIDGE_PLAN.md", PIN)
    records = []
    grids = []
    started = monotonic()
    for period, (start, stop) in simple.bounds()[0].items():
        for key in d.FAMILY:
            r, frame = select(env.t, key, period, start, stop)
            records.extend(r)
            grids.append(frame)
    picked = pd.DataFrame(records)
    print("已按训练窗口复算", len(picked), round(monotonic() - started, 1), flush=True)
    bank = policies(picked)
    out, packed = ledgers(env, bank)
    out.update(picked=picked, bank=pd.concat(grids, ignore_index=True))
    return out, {*packed, "bank"}


def ledgers(env, bank, multi=False):
    """为每条独立策略生成跨期日账。相同规则只合账一次，名称和来源仍保留。"""
    from collections import defaultdict

    env.policy.update(bank)
    prev = ac.early_env()
    prev.policy.update(bank)
    details = defaultdict(list)
    curves = []
    years = []
    risk = []
    summary = []
    rules = []
    cache = {}
    for i, (tag, p) in enumerate(bank.items()):
        rules.extend(d.encode(p, tag))
        ref = tuple(p.items()) if isinstance(p, dict) else p
        if ref not in cache:
            daily, annual, rr, full = None, [], [], None
            for start in (
                (ac.START, ac.RECENT)
                if isinstance(p, dict)
                else (ac.START, ac.RECENT, ac.MAIN, ac.EARLY)
            ):
                modes = (
                    (
                        "matched",
                        "direct",
                        "five",
                        "joint",
                        "late",
                        "onecent",
                        "joint_late",
                    )
                    if start == ac.START
                    else ("matched", "direct")
                )
                for mode in modes:
                    g, vals, r = ac.year_set(
                        prev if start == ac.EARLY else env,
                        tag,
                        start,
                        mode,
                        mode == "matched" and start != ac.EARLY,
                    )
                    annual.extend(vals)
                    rr.extend(r)
                    if start != ac.START or mode != "matched":
                        continue
                    daily = ac.daily(g, tag)
                    full = audit.validate(env, p)
                    stats = ac.diagnostics(tag, g, full)
                    if not isinstance(p, dict) and not multi:
                        v = clock_share(
                            env.t,
                            env.t.day.searchsorted(ac.START),
                            env.tr,
                            *co.packs(env.t, [p]),
                        )
                        np.testing.assert_allclose(
                            v[0], stats["trigger6"], atol=1.0e-10
                        )
            cache[ref] = (daily, annual, rr, full, stats)
        daily, annual, rr, full, stats = cache[ref]
        curves.append(daily.assign(tag=tag))
        years.extend({**v, "tag": tag} for v in annual)
        risk.extend({**v, "tag": tag} for v in rr)
        summary.append({**stats, "tag": tag})
        ac.save_part(details, full, tag, env)
    out = dict(
        annual=pd.DataFrame(years),
        nav=pd.concat(curves, ignore_index=True),
        risk=pd.DataFrame(risk),
        overview=pd.DataFrame(summary),
        policy=pd.DataFrame(rules),
    )
    out.update({k: pd.concat(v, ignore_index=True) for k, v in details.items()})
    return out, {"nav", "risk", "annual", *details}
