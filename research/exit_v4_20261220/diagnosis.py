"""按实际承接资金重走分支失联和日期组合，重算每个触发日与实际到账日的暴露。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd
from numba import njit, prange

from research.duo_v4_20261220 import portfolio as po
from research.multi_v4_20261220 import metrics

from . import design as d
from . import engine as e
from . import readouts as ro
from . import shocks as sh
from . import shortlist

PIN = "b027f482f8282915588450fe170e3d71ae77a26fce38b5e2eb28238bf50e230d"
NAMES = tuple(
    """H_Kpair Four_H_Kpair Four_H_G50 F_KK_6_25 F_GK_6_25
B_KK_atr33_25 B_GK_atr33_25 B_KK_atr50_25 B_GK_atr50_25
BL_KK_limited_reg BL_GK_limited_reg BL_KK_nosix_reg BL_GK_nosix_reg
X_KK_one6 X_GK_one6 C_KK_main C_GK_main""".split()
)
DEFECTS = {
    1: "slice",
    2: "residual",
    3: "late",
    4: "leader",
    5: "breakout",
    6: "whole",
    7: "after",
    8: "lead2",
    9: "lead6",
}


def distribution(env, tags, source=ro):
    orders = source.split("orders", tags)
    parts = source.split("parts", tags)
    ledgers = source.split("nav", tags)
    all_series = []
    sums = []
    for tag in tags:
        sold = orders[tag].query("action=='sell' and px>0").copy()
        p = parts[tag].query("sell>0")
        cash = ledgers[tag].set_index("day").nav.shift(fill_value=1.0)
        sold = sold.merge(
            p[["wallet", "signal", "buy", "cost"]],
            on=["wallet", "signal"],
            validate="m:1",
        )
        assert sold.day.gt(sold.buy).all() and sold.decided.lt(sold.day).all()
        np.testing.assert_allclose(sold.groupby(["wallet", "signal"]).ratio.sum(), 1.0)
        sold["amount"] = sold.ratio * sold.cost / cash.loc[sold.buy].to_numpy()
        for leg, field in product((0, 1), ("trigger_age", "age")):
            use = sold[sold.leg == leg]
            f = use.groupby(field).amount.sum()
            assert len(f)
            f = f / f.sum()

            def fv(i):
                return float(f.get(i, 0))

            if not leg:
                col = "trigger6" if field == "trigger_age" else "sale6"
                np.testing.assert_allclose(
                    fv(6), source.overview().at[tag, col], atol=1.0e-9
                )
            sums.append(
                dict(
                    tag=tag,
                    leg=leg,
                    date=field,
                    most=int(f.idxmax()),
                    highest=f.max(),
                    hh=(f**2).sum(),
                    effective=1 / (f**2).sum(),
                    age2=fv(2),
                    age6=fv(6),
                    age7=fv(7),
                )
            )
            all_series.extend(
                dict(tag=tag, leg=leg, date=field, age=int(i), fraction=v)
                for i, v in f.items()
            )
    return dict(age_hist=pd.DataFrame(all_series), concentration=pd.DataFrame(sums))


def fault_split(env, jobs):
    results = []
    pressure = []
    released = []
    blocked = []
    for tag in jobs.tags:
        if tag not in d.OLD and not isinstance(env.policy[tag], dict):
            for mode in ("matched", "joint", "late"):
                row, steps = shortlist.freeze(env, tag, mode)
                released.append(row)
                blocked.extend(steps)
        for defect, label in DEFECTS.items():
            a = jobs.fresh.copy()
            a[:, 2] = defect
            g, details = env.inspect(tag, ev=a)
            v = metrics.measure(g)
            if defect == 3:
                x = env.pair(tag, mode="late")[0]
                np.testing.assert_allclose(
                    g[["nav", "used", "release"]],
                    x[["nav", "used", "release"]],
                    atol=1.0e-10,
                )
            if defect == 5:
                assert details["orders"].fail.sum() > 0
            sold = details["orders"].query("action=='sell' and fail==1")
            results.append(
                dict(
                    tag=tag,
                    trial=label,
                    failed=len(sold),
                    mornings=sold.day.nunique(),
                    **v,
                )
            )
            book = details["marks"]
            curve = book[(book.day > v["peak"]) & (book.day <= v["trough"])]
            np.testing.assert_allclose(
                curve.growth.sum(), np.log1p(-v["dd"]), atol=1.0e-10
            )
            pressure.extend(
                dict(tag=tag, trial=label, **r)
                for r in curve[
                    [
                        "day",
                        "signal",
                        "wallet",
                        "leg",
                        "buy",
                        "symbol",
                        "growth",
                        "used",
                        "release",
                        "age",
                    ]
                ].to_dict("records")
            )
        for side, defect in product((0, 1), (3, 4, 5)):
            a, b = jobs.fresh.copy(), jobs.fresh.copy()
            (a, b)[side][:, 2] = defect
            g = env.pair(tag, ev=(a, b))[0]
            results.append(
                dict(tag=tag, trial=DEFECTS[defect] + str(side), **metrics.measure(g))
            )
    return dict(
        branch=pd.DataFrame(results),
        draw=pd.DataFrame(pressure),
        frozen=pd.DataFrame(released),
        frozen_days=pd.DataFrame(blocked),
    )


@njit(cache=True)
def fills(x, y, i, side):
    col = 7 if side == 0 else 21
    return x[i, col] > 0 or y[i, col] > 0


@njit(cache=True, parallel=True)
def second(t, lo, tr, left, right, idx, w, dates, direction):
    """第一次故障之前路径确定。第二次失联只需对第一次导致的新路径有成交的日子求解。"""
    n = len(t.day) - lo
    buf = np.full((len(dates), n + 1, 4), -1.0)
    for a in prange(len(dates)):
        j = dates[a]
        side = direction[a]
        ev = np.zeros((len(t.day), 4), np.int32)
        ev[lo + j, side] = -1
        x, y = e.linked(t, left, right, idx, lo, len(t.day), 0, 0, ev, ev, tr)
        _, base = po.assemble(x, y, w[lo:], True, False)
        for k in range(n):
            if (k < j) or (k == j and side == 1):
                continue
            if fills(x, y, k, 1):
                ev[lo + k, 1] = -1
                u, v = e.linked(t, left, right, idx, lo, len(t.day), 0, 0, ev, ev, tr)
                _, result = po.assemble(u, v, w[lo:], True, False)
                ev[lo + k, 1] = 0
                buf[a, k, 0], buf[a, k, 1] = result[0], result[1]
            if k > j and side == 1 and fills(x, y, k, 0):
                ev[lo + k, 0] = -1
                u, v = e.linked(t, left, right, idx, lo, len(t.day), 0, 0, ev, ev, tr)
                _, result = po.assemble(u, v, w[lo:], True, False)
                ev[lo + k, 0] = 0
                buf[a, k, 2], buf[a, k, 3] = result[0], result[1]
        buf[a, n, 0] = buf[a, n, 2] = base[0]
        buf[a, n, 1] = buf[a, n, 3] = base[1]
    return buf


def pairs(env, jobs):
    rows = []
    for tag in jobs.tags:
        g, _, x, y = env.pair(tag)
        n = len(g)
        buy = np.flatnonzero(x[:, 7] + y[:, 7])
        sell = np.flatnonzero(x[:, 21] + y[:, 21])
        dates = np.r_[buy, sell]
        sides = np.r_[np.zeros(len(buy), np.int32), np.ones(len(sell), np.int32)]
        assert buy.min() >= 2 and sell.min() >= 2
        raw = second(env.t, jobs.lo, env.tr, *jobs.spec[tag], dates, sides)
        for key in ("sells", "mix"):
            flags = np.flatnonzero((sides == 1) if key == "sells" else sides >= 0)
            by = sides[flags] * 2 if key == "mix" else np.zeros(len(flags), np.int32)
            sub = np.stack(
                [raw[a, :, k : k + 2] for a, k in zip(flags, by, strict=True)]
            )
            # 未发生任何成交的日子为原路径，未改变第二次成交的情形由首日空仓的无效故障作代表。
            basic = np.array([g.nav.iloc[-1] - 1, g.dd.max()])
            for j, name in enumerate(("gain", "dd")):
                seek = (sub[:, :, j] if j else -sub[:, :, j]).copy()
                seek[sub[:, :, 1] < 0] = -np.inf
                a, k = np.unravel_index(seek.argmax(), seek.shape)
                b = flags[a]
                i = dates[b]
                first = sides[b]
                later = 1 if key == "sells" else 1 - first
                if seek[a, k] < basic[j] * (1 if j else -1):
                    i, k = 0, 1
                    row = basic
                else:
                    row = sub[a, k].copy()
                if k == n:
                    k = 0
                ev = jobs.fresh.copy()
                ev[jobs.lo + i, first] = -1
                ev[jobs.lo + k, later] = -1
                check, info = env.inspect(tag, ev=ev)
                v = metrics.measure(check)
                np.testing.assert_allclose(row, [v["gain"], v["dd"]], atol=1.0e-10)
                rows.append(
                    dict(
                        tag=tag,
                        case=key,
                        objective=name,
                        count=n * (n - 1) // 2 if key == "sells" else n * n,
                        solved=int((sub[:, :, 1] >= 0).sum()),
                        first_day=g.index[i],
                        first_side=int(first),
                        second_day=g.index[k],
                        second_side=int(later),
                        **v,
                    )
                )
    return pd.DataFrame(rows)


def run(env):
    ro.attach(env)
    d.verify("DIAGNOSIS_PLAN.md", PIN)
    jobs = sh.Tests(env, NAMES)
    data = distribution(env, [k for k in ro.ALL if k in env.policy])
    data.update(fault_split(env, jobs))
    print("实际与触发分布、领涨与突破延卖", len(data["branch"]), flush=True)
    data["paired"] = pairs(env, jobs)
    return data, {"draw", "frozen_days", "age_hist"}
