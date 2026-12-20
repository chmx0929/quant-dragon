"""按原位置改变单一维度，拆开质量、持仓、市况和资金的作用。伪输入只从过去向后平移。"""

from __future__ import annotations

from dataclasses import replace
from itertools import product

import numpy as np
import pandas as pd

from . import batch, catalog
from . import rules as r

TAGS = ("H10", "H75", "H0", "P20", "S20", "H50", "H20", "H_serial", "D10", "R47")
MODES = ("matched", "direct", "joint", "joint_late", "adverse", "late")
CONTINUOUS = {
    "life": (2, 3, 4, 5, 6, 7, 8),
    "life_b": (2, 3, 4, 5),
    "extra": (0, 1, 2, 3, 4, 5),
    "trail": (0, 1, 2, 3, 4, 5),
    "lead": (0, 20, 30, 40, 45, 50, 55, 60, 70, 80, 100),
    "br": (0, 5, 10, 15, 20, 25, 30, 40, 50),
    "wait": (0, 1, 2, 3, 4),
    "lift": (0, 10, 20, 25, 30, 35, 40, 45, 50, 60),
    "hurdle": (-50, -25, -10, 0, 10, 25, 50),
    "edge": (-50, -20, 0, 10, 15, 20, 25, 30, 35, 40, 45, 50, 60, 75, 100),
    "surround": (-50, -25, -15, -10, -5, 0, 5, 10, 25, 50),
    "strong": (-10, 0, 5, 10, 15, 20, 25, 40, 50),
    "start": (1, 2, 3, 4, 5),
    "unit": (50, 75, 85, 90, 95, 100, 105, 110, 115, 125),
    "share": (25, 33, 50, 67, 75, 90, 100),
    "parallel": (0, 25, 33, 50, 67, 75, 85, 90, 100),
    "cap": (50, 60, 625, 65, 70, 75, 80, 85, 90, 95, 100),
    "bid_adj": (-25, 0, 10, 25, 35, 40, 45, 50, 55, 60, 75, 100),
    "protect": (0, 100, 125, 150, 175, 190, 200, 210, 225, 250, 275, 300, 350),
    "setback": (0, 10, 20, 25, 50, 75, 100, 150),
}
DISCRETE = dict(
    feasible=range(3),
    hold=range(8),
    quality=range(8),
    market=range(7),
    both=range(3),
    improve=(0, 1),
    cool=(0, 1),
)


def neighbors(p):
    yield "default", "reference", 0, 0, p
    for name, x in (("fast", p.left), ("slow", p.right)):
        fields = {**CONTINUOUS, **DISCRETE}
        for key, values in fields.items():
            if name == "slow" and key not in (
                "life",
                "life_b",
                "trail",
                "lead",
                "br",
                "unit",
                "wait",
                "lift",
            ):
                continue
            if name == "fast":
                if not x.parallel and key in ("bid_adj", "cap", "parallel", "feasible"):
                    continue
                if not x.protect and key in ("protect", "setback", "cool"):
                    continue
                if x.style == 3 and key in (
                    "hurdle",
                    "edge",
                    "start",
                    "share",
                    "quality",
                    "improve",
                ):
                    continue
                if key == "share" and x.protect and not x.liquidate:
                    continue
            old = getattr(x, key)
            for j, value in enumerate(values):
                if value == old:
                    continue
                gap = (
                    abs(list(values).index(old) - j)
                    if key in CONTINUOUS and old in values
                    else -1
                )
                alt = x._replace(**{key: value})
                yield (
                    name,
                    key,
                    value,
                    gap,
                    replace(p, **{("left" if name == "fast" else "right"): alt}),
                )
    w = p.funds
    for key, values in (
        ("method", range(10)),
        ("span", range(1, 21)),
        ("a", range(5, 100, 5)),
        ("b", range(5, 100, 5)),
    ):
        for j, v in enumerate(values):
            if v != getattr(w, key):
                gap = (
                    -1
                    if key == "method"
                    else abs(list(values).index(getattr(w, key)) - j)
                )
                yield "money", key, v, gap, replace(p, funds=w._replace(**{key: v}))


def changed(data, parts):
    dimensions = pd.DataFrame(
        [(k, *entry[:4]) for k, v in parts.items() for entry in v],
        columns="tag side axis value step".split(),
    )
    policies = [entry[-1] for v in parts.values() for entry in v]
    tables = []
    for mode in MODES:
        a = batch.frame(data, policies, mode=mode)
        tables.append(pd.concat([dimensions, a], axis=1).assign(mode=mode))
    return pd.concat(tables, ignore_index=True)


def summarized(table):
    rows = []
    for (k, m), group in table.groupby(["tag", "mode"]):
        base = group[group.side == "default"].iloc[0]
        for (side, axis), pool in list(group.groupby(["side", "axis"])) + [
            (("all", "all"), group)
        ]:
            if side == "default":
                continue
            for name, close in (
                ("range", pool[pool.side != "default"]),
                ("one", pool[pool.step == 1]),
            ):
                if not len(close):
                    continue
                delta = close.gain - base.gain
                for type_, x in (("all", close), ("moving", close[delta.abs() > 1e-9])):
                    if not len(x):
                        continue
                    worst = x.loc[x.gain.idxmin()]
                    rows.append(
                        dict(
                            tag=k,
                            mode=m,
                            side=side,
                            axis=axis,
                            scope=name,
                            include=type_,
                            n=len(x),
                            better=(x.gain > base.gain + 1e-9).sum(),
                            worse=(x.gain < base.gain - 1e-9).sum(),
                            min_gain=x.gain.min(),
                            max_gain=x.gain.max(),
                            median=x.gain.median(),
                            p10=x.gain.quantile(0.1),
                            worst_dd=x.dd.max(),
                            typical_dd=x.dd.median(),
                            min_sr=x.sharpe.min(),
                            median_sr=x.sharpe.median(),
                            min_win=x.win.min(),
                            worst_side=worst.side,
                            worst_axis=worst.axis,
                            worst_value=worst.value,
                        )
                    )
    return pd.DataFrame(rows)


def capital(data, models):
    choices = [r.Funds(0, x, x) for x in range(5, 100, 5)]
    choices.extend(
        r.Funds(m, a, 100 - a, span)
        for m, span, a in product((1, 6, 7, 8), range(1, 21), range(5, 100, 5))
        if a != 50
    )
    choices.extend(
        r.Funds(m, a, b, span)
        for m, span, a, b in product(
            (1, 8), (4, 10, 20), range(5, 100, 5), range(5, 100, 5)
        )
        if a != b and a + b != 100
    )
    choices.extend(
        r.Funds(m, a, b)
        for m, a, b in product((2, 3, 4, 5, 9), range(5, 100, 5), range(5, 100, 5))
        if a != b
    )
    assert len(choices) == len(set(choices))
    dimensions = pd.DataFrame(choices)
    out = []
    for k in ("H10", "H75", "H0", "S20", "D10", "R47"):
        policies = [replace(models[k], funds=w) for w in choices]
        a = dimensions.copy()
        for mode in ("matched", "joint", "joint_late"):
            z = batch.frame(data, policies, mode=mode)
            for col in ("gain", "dd", "sharpe", "win", "top3", "vol"):
                a[mode + "_" + col] = z[col]
        out.append(a.assign(tag=k))
    return pd.concat(out, ignore_index=True)


def fake(data, plans):
    # 取消一路或用过去的分数代替今天。位移按历史合格信号数或交易日数，头部归零，严禁首尾相接。
    t = data.t
    q = data.feed.q
    m = data.feed.m
    dates = np.flatnonzero(t.code >= 0)
    out = []
    for group, cap in (
        ("quality", 60),
        ("market", 120),
        ("funds", 120),
        ("exit", 120),
        ("history", 120),
    ):
        scores = []
        for lag in range(cap + 1):
            y = data.feed
            if group == "quality":
                dummy = np.zeros_like(q)
                dummy[dates[lag:]] = q[dates[: len(dates) - lag]]
                y = y._replace(q=dummy)
            elif group == "history":
                dummy = np.zeros_like(y.hist)
                dummy[lag:] = y.hist[: len(m) - lag]
                y = y._replace(hist=dummy)
            else:
                u = m.copy()
                cols = (
                    [1]
                    if group == "funds"
                    else list(range(2, m.shape[1]))
                    if group == "exit"
                    else list(range(m.shape[1]))
                )
                u[:lag, cols] = 0
                u[lag:, cols] = m[: len(m) - lag, cols]
                y = y._replace(m=u)
            src = replace(data, feed=y)
            for mode in ("matched", "joint_late"):
                a = batch.frame(src, plans, mode=mode)
                scores.append(
                    a.rename_axis("tag")
                    .reset_index()
                    .assign(component=group, shift=lag, mode=mode)
                )
        out.extend(scores)
    return pd.concat(out, ignore_index=True)


def run(data):
    plans = catalog.from_archive(TAGS)
    parts = {k: list(neighbors(v)) for k, v in plans.items()}
    z = changed(data, parts)
    return dict(
        changes=z,
        profiles=summarized(z),
        funds=capital(data, plans),
        placebo=fake(data, plans),
    )
