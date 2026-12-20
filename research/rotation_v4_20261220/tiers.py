"""先看候选是否占优，再决定提前触发多少。二级门不修改当日有效的委托，不提前看第二天穿价。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from . import batch, grid
from . import engine as e
from . import matched as h
from . import rules as r
from .inputs import Feed, check

# 前两项是固定整笔和固定半份，后面才是动态份额。
ORDERS = [(4, 100, 0), (4, 50, 0)] + [
    (k, 50, v)
    for k, values in (
        (11, (-75, -50, -25, 0, 25)),
        (12, (10, 20, 30, 40, 50)),
        (13, (50, 60, 75, 90, 110)),
        (14, (0, 20, 40, 60, 80)),
        (15, (60, 80, 100, 120, 140)),
    )
    for v in values
]
BASIC = [0, 1, 5, 9, 14, 20, 24]
GROUPS = ("tiers", "entry", "holding", "cash")
COLUMNS = e.FIELDS + ["piece", "whole", "remainder", "split"]


def axes(group):
    if group == "tiers":
        return dict(
            rule=range(len(ORDERS)),
            money=(0, 1, 2, 3, 4),
            cap=(625, 75, 100),
            quality=(1, 3, 5, 7),
            edge=(20, 40, 60),
            strong=(0, 15),
            price=(0, 50),
            first=(1, 2),
            hurdle=(-10, 0, 20),
        )
    if group == "entry":
        return dict(
            rule=BASIC,
            money=(1, 2, 3),
            cap=(75, 100),
            quality=(3, 7),
            lead=(40, 50, 60),
            s_lead=(50, 60, 70),
            br=(10, 20, 30, 50),
            s_br=(0, 10, 20),
            price=(0, 25, 50, 75),
            ask=(0, 1),
            protect=(0, 200),
        )
    if group == "holding":
        return dict(
            rule=BASIC,
            money=(0, 2, 3),
            cap=(75, 100),
            quality=(3, 7),
            life=(3, 4, 5),
            s_life=(6, 7, 8),
            life_b=(2, 3, 4),
            extra=(0, 2, 3, 4, 5),
            market=(1, 3, 5),
            hold=(3, 4, 7),
            trail=(1, 2, 3),
        )
    if group == "cash":
        return dict(
            rule=BASIC,
            money=(0, 1, 2, 3, 4, 5, 6, 7, 8),
            cap=(625, 70, 75, 85, 100),
            first=(1, 2),
            quality=(3, 7),
            size=(25, 50, 75),
            parallel=(50, 75, 100),
            price=(0, 50),
            hurdle=(0, 20),
            protect=(0, 200),
        )
    raise KeyError(group)


def setting(base, rule, size=50, first=2, ask=1, **kw):
    style, portion, limit = ORDERS[rule]
    portion = size if portion == 50 else 100
    costs = {} if ask else dict(lift=0, wait=0, s_lift=0, s_wait=0)
    return h.h(
        "both",
        base=base,
        style=style,
        weak=limit,
        share=portion,
        start=first,
        **costs,
        **kw,
    )


def recover(base, group, idx):
    a = axes(group)
    ix = np.unravel_index(idx, tuple(map(len, a.values())))
    return setting(base, **{k: v[j] for j, (k, v) in zip(ix, a.items(), strict=True)})


def setup(base, group):
    a = axes(group)
    n = int(np.prod(list(map(len, a.values()))))
    jobs = np.empty((n, 3), np.int32)
    codes = {}
    weights = {}
    for j, vec in enumerate(product(*a.values())):
        p = setting(base, **dict(zip(a, vec, strict=True)))
        jobs[j] = (
            codes.setdefault(p.left, len(codes)),
            codes.setdefault(p.right, len(codes)),
            weights.setdefault(p.funds, len(weights)),
        )
    return np.array(list(codes), np.int32), np.array(list(weights), np.int32), jobs


@njit(cache=True, parallel=True)
def measured(t, signals, arms, money, index, lo, mode, lag, ev):
    out = np.zeros((len(index), 25))
    d = np.zeros((0, 0))
    b = np.zeros((0, 0, 0))
    q = np.zeros(len(t.day), np.int32)
    for j in prange(len(index)):
        f = Feed(t, signals[0], signals[1], signals[2], signals[3], signals[4])
        u, v, w = index[j]
        arr = np.empty((1, 2, arms.shape[1]), np.int32)
        arr[0, 0] = arms[u]
        arr[0, 1] = arms[v]
        e.trade(
            f,
            arr,
            money[w : w + 1],
            q,
            lo,
            len(t.day),
            mode,
            lag,
            ev,
            out[j],
            d,
            b,
            b,
            np.empty(0),
        )
    return out


def evaluate(data, base, group):
    params = setup(base, group)
    d = len(data.days) - data.lo()
    x = measured(data.t, data.feed[1:], *params, data.lo(), 0, 0, e.faults(data.t))
    anchors = batch.frame(data, r.OLD)
    n = len(x)
    valid = np.ones(n, bool)
    levels = []
    pressure = []
    for mode in grid.MODES:
        a = x if mode == "matched" else grid.calculate(data, data.lo(), params, mode)
        levels.append(grid.value(a, d))
        pressure.append(a[:, [0, 1, 4]])
        valid &= a[:, 3] * 242 >= d * 8
    u = np.stack(levels)
    scores = 0.5 * u.mean(0) + 0.25 * u.min(0) + 0.25 * u[0]
    risk = np.stack(pressure)
    worst = np.max(risk[:, :, 1], axis=0)
    floor = np.min(risk[:, :, 0], axis=0)
    shape = axes(group)
    summary = []
    effects = []
    winners = []
    head = dict(group=group, base=base)
    decision = np.arange(n).reshape(len(shape["rule"]), -1)
    mix = (x[:, 21] > 0) & (x[:, 22] > 0)
    active = mix & (x[:, 14] >= 3) & grid.okclean(x)
    high = (x[:, 14] >= 3) & (x[:, 21] >= 2) & grid.okclean(x)
    for key, which in (
        ("any", valid),
        ("mixed", valid & mix),
        ("active", valid & active),
        ("slices", valid & high),
    ):
        if not np.any(which):
            continue
        summary.append(
            dict(
                **head,
                kind=key,
                n=which.sum(),
                median=np.median(x[which, 0]),
                maximum=x[which, 0].max(),
                sr=x[which, 4].max(),
                dd=x[which, 1].min(),
                **{
                    "beat_" + k: grid.beat(x[which], line.to_numpy()).sum()
                    for k, line in anchors.iterrows()
                },
            )
        )
        for kind, v in (
            ("score", scores),
            ("gain", x[:, 0]),
            ("sharpe", x[:, 4]),
            ("floor", floor),
            ("stress", levels[-1]),
        ):
            a = np.where(which, v, -np.inf).argmax()
            winners.append(
                dict(
                    **head,
                    kind=key,
                    how=kind,
                    idx=a,
                    score=scores[a],
                    floor=floor[a],
                    worst_dd=worst[a],
                    **dict(zip(COLUMNS, x[a], strict=True)),
                )
            )
    cube = np.column_stack([x[:, [0, 1, 2, 4]], pressure[-1][:, [0, 1]], scores])
    columns = ("gain", "dd", "win", "sharpe", "stress", "stress_dd", "score")
    for j, k in enumerate(shape["rule"]):
        if j < 2:
            continue
        key = decision[j]
        for y in (0, 1):
            for subset in ("all", "actual"):
                pick = mix[key] if subset == "actual" else np.ones(len(key), bool)
                if not pick.any():
                    continue
                v = key[pick]
                delta = h.effects(cube[v], cube[decision[y][pick]], columns)
                effects.append(
                    dict(
                        **head,
                        rule=k,
                        style=ORDERS[k][0],
                        threshold=ORDERS[k][2],
                        against=("full", "part")[y],
                        section=subset,
                        mixed=mix[v].sum(),
                        **delta,
                    )
                )
    # 核对普通核和附加计数核给出同一主估值，随机位置覆盖所有二级门。
    ii = np.linspace(0, n - 1, 300, dtype=np.int32)
    test = batch.frame(data, [recover(base, group, i) for i in ii])
    np.testing.assert_allclose(test, x[ii, : e.NSTAT], atol=1e-10)
    digest = sha256(
        np.round(np.column_stack([x, scores, u.T]), 10).astype("<f8").tobytes()
    ).hexdigest()
    return (
        winners,
        summary,
        effects,
        [
            dict(
                **head,
                positions=n,
                eligible=valid.sum(),
                mixed=mix.sum(),
                digest=digest,
            )
        ],
    )


def run(data):
    check()
    tables = {"peaks": [], "summary": [], "effects": [], "size": []}
    start = monotonic()
    for group, base in product(GROUPS, grid.BASES):
        test = evaluate(data, base, group)
        for k, items in zip(tables, test, strict=True):
            tables[k].extend(items)
        print(
            group,
            base,
            test[-1][0]["positions"],
            round(monotonic() - start, 1),
            flush=True,
        )
    return {k: pd.DataFrame(v) for k, v in tables.items()}
