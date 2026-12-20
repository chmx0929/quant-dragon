"""两份账户的资金复位、自然漂移、动态分配和只依据已知回撤减仓。"""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from itertools import product

import numpy as np
import pandas as pd

from research.multi_v4_20261220.rules import SCENES

from . import basis as b
from . import portfolio as po

PIN = "b380821a02c7c72c9358f3049639abb2ca40c051ba7761461c72fb1013dba448"
LIMITS = (0, 0.03, 0.04, 0.05, 0.06, 0.075, 0.10, 0.15)
AT = ("matched", "direct", "five", "joint", "late")
MIX = (
    "WK",
    "WG",
    "GK",
    "wide_group_WK",
    "balanced",
    "group_WK",
    "group_KG",
    "primary_funded",
    "peak_sr",
    "wide_balanced",
    "wide_group_KG",
    "size_funded",
    "size_peak_score",
    "size_balanced",
    "size_peak_sr",
    "robust_pressure_all",
    "primary_pressure_main",
    "spanning",
)
DISTRIBUTE = (
    "WK",
    "WG",
    "GK",
    "balanced",
    "group_WK",
    "group_KG",
    "primary_funded",
    "peak_sr",
    "wide_balanced",
    "wide_group_KG",
    "size_funded",
    "size_peak_score",
    "size_balanced",
    "size_peak_sr",
    "robust_pressure_all",
    "primary_pressure_main",
    "spanning",
)
DRIFT = tuple((r, "fixed", x / 20) for r, x in product((True, False), range(1, 20)))
CHANGE = tuple((True, f"{k}_{n}", 0.5) for k, n in product(po.DYNAMIC, (121, 242, 484)))


def per(p, z):
    if isinstance(p, dict):
        return {k: per(v, z) for k, v in p.items()}
    return p._replace(gross_guard=z)


def guard(p, z):
    return replace(p, left=per(p.left, z), right=per(p.right, z))


def settings(opts, q):
    data = {}
    for who in (
        "WK",
        "wide_group_WK",
        "GK",
        "size_peak_score",
        "wide_balanced",
        "size_funded",
    ):
        for value, name in ((0.05, "five"), (0.075, "seven")):
            data[who + "_" + name] = guard(opts[who], value)
    for k in ("WK", "WG", "GK", "wide_group_WK", "size_peak_score"):
        data[k + "_drift"] = replace(opts[k], reset=False)
    for k in ("WK", "GK", "WG"):
        for how in po.DYNAMIC:
            data[k + "_" + how] = replace(opts[k], policy=how + "_242")
    data["WK75"] = replace(opts["WK"], share=0.75)
    data["K15half"] = replace(opts["size_peak_score"], share=0.5)
    # W 与 K 保持各自原仓位，只交换买价或退出，供分解同一标的的报价与卖出时机。
    for i, j in product(("W", "K"), repeat=2):
        data["swap_" + i + j] = b.Pair(
            b.change(q["W"], b.shape(q[i])), b.change(q["K"], b.shape(q[j]))
        )
    return data


def getpaths(t, p, start, mode):
    lo = t.day.searchsorted(start)
    empty = np.zeros((len(t.day), 2), np.int8)
    return po.independent(
        t, *po.clocks(t, p), lo, len(t.day), SCENES.index(mode), empty, empty
    )


def result(s):
    return dict(zip(po.FIELDS, s, strict=True))


def capital(a, opts):
    t = a.tape
    rows = []
    for tag in DISTRIBUTE:
        p = opts[tag]
        for start in (b.G, b.MAIN, b.R):
            dates = t.day[t.day >= start]
            for mode in AT if start == b.G else b.MODES:
                x, y, n = getpaths(t, p, start, mode)
                for reset, how, w in (*DRIFT, *CHANGE):
                    new = replace(p, share=w, reset=reset, policy=how)
                    use = po.adjust(x, y, po.mandate(dates, new), *po.param(new))
                    z, m = po.assemble(x, y, use, reset, True)
                    if reset:
                        updated = z[:, 23].astype(bool)
                        taken = use[np.flatnonzero(updated) - 1]
                    else:
                        taken = z[:, 15]
                    rows.append(
                        dict(
                            tag=tag,
                            origin=start,
                            mode=mode,
                            share=w,
                            reset=reset,
                            policy=how,
                            conflicts=n,
                            changes=z[:, 23].sum(),
                            shared=z[:, 18].sum(),
                            actual_min=taken.min(),
                            actual_mean=taken.mean(),
                            actual_max=taken.max(),
                            **result(m),
                        )
                    )
    return pd.DataFrame(rows)


def count(x, r):
    # 一笔漏买可能改变日后历史，分别报告触发的计划和已成交份数。
    eligible = (
        (x[:, 2] >= r.gross_guard) & (x[:, 6] > 0)
        if r.gross_guard > 0
        else np.zeros(len(x), bool)
    )
    return int(eligible.sum()), int((eligible[:-1] & (x[1:, 7] > 0)).sum())


def test(t, p, start, mode, wts):
    x, y, n = getpaths(t, p, start, mode)
    lp, lf = count(x, p.left)
    rp, rf = count(y, p.right)
    for w in wts:
        _, m = po.assemble(x, y, np.full(len(x), float(w)), True, False)
        yield dict(
            origin=start,
            mode=mode,
            share=w,
            conflicts=n,
            guard_l=lp,
            guard_r=rp,
            guarded=lf + rf,
            **result(m),
        )


def s_guard(a, q):
    t = a.tape
    extra = []
    out = {}
    for k in b.FRONT:
        r = q[k]
        if r.gate == 4:
            out[k] = r
            continue
        col = t.budget[:, r.weight, :].copy()
        mask = a.meta.S_cut.to_numpy()
        col[:, mask] = np.rint(col[:, mask] * 0.5 * 2500) / 2500
        out[k] = r._replace(weight=t.budget.shape[1] + len(extra))
        extra.append(col)
    return t._replace(
        budget=np.concatenate([t.budget, np.stack(extra, axis=1)], axis=1)
    ), b.fixed(out)


def months(day):
    z = day // 100
    return day[np.r_[True, z[1:] != z[:-1]]]


def protection(a, q, opts):
    assert (
        sha256(
            (b.HERE / "GUARD_PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    t = a.tape
    tuned = []
    rolling = []
    for tag in MIX:
        p = opts[tag]
        fixed = tag in ("WK", "WG", "GK")
        wts = np.arange(1, 20) / 20 if fixed else [p.share]
        for z in LIMITS:
            v = guard(p, z)
            for start in (b.MAIN, b.G, b.R):
                for mode in AT if start == b.G else b.MODES:
                    tuned.extend(
                        dict(tag=tag, level=z, **r)
                        for r in test(t, v, start, mode, wts)
                    )
            if tag in (
                "WK",
                "wide_group_WK",
                "GK",
                "WG",
                "size_peak_score",
                "wide_balanced",
                "size_funded",
            ):
                for first in (b.MAIN, b.G):
                    days = t.day[t.day >= first]
                    for day in months(days):
                        n = len(t.day) - t.day.searchsorted(day)
                        if n < 242:
                            continue
                        for mode in ("matched", "joint") if first == b.G else b.MODES:
                            r = next(test(t, v, day, mode, [v.share]))
                            rolling.append(
                                dict(tag=tag, first=first, level=z, days=n, **r)
                            )
    controlled = []
    tg, pairs = s_guard(a, q)
    for label, p in pairs.items():
        for s in (b.MAIN, b.G, b.R):
            for m in AT if s == b.G else b.MODES:
                controlled.extend(
                    dict(tag=label, **r) for r in test(tg, p, s, m, [0.25, 0.5, 0.75])
                )
    return dict(
        guard=pd.DataFrame(tuned),
        guard_dates=pd.DataFrame(rolling),
        high_board=pd.DataFrame(controlled),
    )


def evidence(a, q, opts):
    return dict(allocation=capital(a, opts), **protection(a, q, opts))
