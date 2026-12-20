"""确实尝试卖出后仍有余股时，是否允许使用收盘可用现金买入新首名。"""

from __future__ import annotations

from dataclasses import replace
from itertools import product

import numpy as np
import pandas as pd

from . import batch, catalog, grid, stress
from . import engine as e
from . import rules as r

TAGS = ("H10", "H75", "H0", "H20", "H_serial", "R47")


def enable(plan, where, gate, cap=75, price=50, budget=50):
    if not gate:
        return plan

    def active(p):
        if p.style not in (0, 3):
            # 已经有同步买入的策略只给原条件增加延卖分支。串行组在本试验中转为常规同步，故另行处理。
            if not p.parallel:
                raise ValueError("串行策略不参与这项对照")
            return p._replace(filter=gate)
        return p._replace(
            parallel=budget, cap=cap, filter=gate, bid_adj=price, feasible=1
        )

    if where in ("fast", "both"):
        plan = replace(plan, left=active(plan.left))
    if where in ("slow", "both"):
        plan = replace(plan, right=active(plan.right))
    return plan


def originals():
    keys = (*TAGS[:4], "R47")
    return catalog.from_archive(keys)


def reduced():
    plan = originals()
    out = plan.copy()
    for k, v in plan.items():
        for where, gate in product(("fast", "slow", "both"), range(8, 13)):
            out[k + "_" + where + "_" + str(gate)] = enable(v, where, gate)
    return out


def settings():
    for k, p in originals().items():
        for life, expiry, span in product((3, 4, 5), (6, 7, 8), (4, 10, 20)):
            q = r.Plan(
                p.left._replace(life=life),
                p.right._replace(life=expiry),
                p.funds._replace(span=span),
            )
            yield (
                dict(
                    base=k,
                    life=life,
                    expiry=expiry,
                    span=span,
                    where="none",
                    gate=0,
                    cap=0,
                    price=0,
                    budget=0,
                ),
                q,
            )
            for where, gate in product(("fast", "slow", "both"), range(8, 13)):
                tune = (
                    [(75, 50, 50)]
                    if where == "fast" and k != "H0"
                    else product((625, 75, 100), (0, 50), (50, 100))
                )
                for cap, price, budget in tune:
                    yield (
                        dict(
                            base=k,
                            life=life,
                            expiry=expiry,
                            span=span,
                            where=where,
                            gate=gate,
                            cap=cap,
                            price=price,
                            budget=budget,
                        ),
                        enable(q, where, gate, cap, price, budget),
                    )


def extremes(data, tag, p):
    z, g, _, _ = e.run(data, p)
    missed = np.flatnonzero(g.release.values > 0) + data.lo()
    scenarios = [[i, 1, -1] for i in missed]
    block = batch.shocks(data, p, scenarios)
    series = block.assign(day=data.days[missed], tag=tag)
    return dict(
        tag=tag,
        n=len(block),
        gain=z.gain,
        win=z.win,
        dd=z.dd,
        sharpe=z.sharpe,
        buys=z.switch_buys,
        minimum=block.gain.min(),
        risk=block.dd.max(),
        worst_gain=series.day.iloc[series.gain.idxmin()],
        worst_dd=series.day.iloc[series.dd.idxmax()],
    ), series


def run(data):
    groups = reduced()
    main = stress.run_modes(data, groups)
    adverse = []
    single = []
    shared = []
    for name, p in groups.items():
        x, z = extremes(data, name, p)
        adverse.append(x)
        single.append(z)
        prior = groups[name.split("_")[0]]
        dates = np.flatnonzero(e.run(data, prior)[1].release.values > 0) + data.lo()
        stats = batch.shocks(data, p, [[i, 1, -1] for i in dates])
        shared.append(stats.assign(day=data.days[dates], tag=name))
    params, plans = zip(*settings(), strict=True)
    grid0 = pd.DataFrame(params)
    for mode in grid.MODES:
        x = batch.frame(data, plans, mode=mode)
        for field in ("gain", "dd", "win", "sharpe", "switch_buys"):
            grid0[mode + "_" + field] = x[field]
    summary = []
    for (base, side, gate), frame in grid0[grid0.gate > 0].groupby(
        ["base", "where", "gate"]
    ):
        match_by = ["base", "life", "expiry", "span"]
        ref = frame[match_by].merge(grid0[grid0.gate == 0], on=match_by, validate="m:1")
        for mode in grid.MODES:
            diff = frame[mode + "_gain"].to_numpy() - ref[mode + "_gain"].to_numpy()
            draw = frame[mode + "_dd"].to_numpy() - ref[mode + "_dd"].to_numpy()
            summary.append(
                dict(
                    base=base,
                    where=side,
                    gate=gate,
                    mode=mode,
                    n=len(diff),
                    up=(diff > 1e-10).sum(),
                    down=(diff < -1e-10).sum(),
                    lower=(draw < -1e-10).sum(),
                    deeper=(draw > 1e-10).sum(),
                    average=diff.mean(),
                    average_dd=draw.mean(),
                )
            )
    return dict(
        table=grid0,
        profile=pd.DataFrame(summary),
        main=main,
        faults=pd.DataFrame(adverse),
        single=pd.concat(single, ignore_index=True),
        common=pd.concat(shared, ignore_index=True),
    )
