"""追加试验。只在已经有的五个快侧规则间按信号分支选，检验柔和调拨和共同漏单。"""

from __future__ import annotations

from itertools import product
from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from research.rotation_v4_20261220.inputs import Feed

from . import account as a
from . import catalog, inputs, omission, pressure, score, sensitivity, storage
from . import common as c
from . import rules as r
from .inputs import DIRECT, FIRST

LABELS = ("M40", "M45", "P45", "G45", "H45")
QUOTES = ((50, 20, 50, 10), (60, 40, 60, 50), (50, 50, 50, 50))
KNOBS = ("leader", "brk", "quote", "share", "span", "power", "width")
PERIODS = ((FIRST, "reg", 887), (DIRECT, "auc", 456))


def grid():
    return pd.DataFrame(
        product(
            LABELS,
            LABELS,
            range(3),
            (50, 67, 80),
            (10, 15, 20, 21, 22),
            range(25, 46, 5),
            (0, 5, 10, 20, 30, 40, 60),
        ),
        columns=KNOBS,
    )


def pair(row, plans):
    lead, b, x, y = QUOTES[int(row.quote)]
    return tuple(
        plans[k].change(
            left=dict(lead=lead, br=b),
            right=dict(lead=x, br=y, share=int(row.share)),
            funds=dict(span=int(row.span), power=int(row.power), width=int(row.width)),
        )
        for k in (row.leader, row.brk)
    )


def schedule(src, row, plans):
    # 信号分支在 T 日收盘确定。只在有新信号、参数需要切换时增加日程行。
    lead, br = pair(row, plans)
    if lead == br:
        return lead
    result = {0: lead}
    current = lead
    for i in np.flatnonzero(src.t.code >= 0):
        p = (lead, br)[src.t.leg[i]]
        if p != current:
            result[int(src.days[i])] = current = p
    return result


def books(g, plans):
    # 两个 plan 的分支不参与日后重判，账户的动作只按建仓信号的索引取数。
    x = np.array(
        [[r.vector(t) for t in pair(row, plans)] for row in g.itertuples()],
        dtype=np.int32,
    )
    assert x.shape == (39375, 2, r.DIM)
    assert np.all(x[:, :, 25] == 100) and np.all(x[:, :, 29 + 25] == 100)
    assert (x[:, 0, 29:] == x[:, 1, 29:]).all()
    return np.ascontiguousarray(
        x[:, :, :58].reshape(len(g), 2, 2, 29)
    ), np.ascontiguousarray(x[:, :, 58:])


@njit(cache=True, parallel=True)
def _run(t, signals, book, weights, index, lo, hi, mode, lag, ev, stats, paths):
    empty1 = np.empty((0, 0))
    empty2 = np.empty((0, 0, 0))
    for k in prange(len(book)):
        a.trade(
            Feed(t, signals[0], signals[1], signals[2], signals[3], signals[4]),
            book[k],
            weights[k],
            index,
            lo,
            hi,
            mode,
            lag,
            ev,
            stats[k],
            empty1,
            empty2,
            empty2,
            paths[k],
        )


def batch(src, params, b, mode="matched", ev=None, trace=False):
    if ev is None:
        ev = a.faults(src.t)
    idx = (src.t.leg == 1).astype(np.int32)
    stats = np.empty((len(params[0]), len(a.NAMES)))
    paths = np.empty((len(stats), len(src.days) - src.lo(b) if trace else 0))
    _run(
        src.t,
        src.feed[1:],
        *params,
        idx,
        src.lo(b),
        len(src.days),
        *a.mode_arg(mode),
        ev,
        stats,
        paths,
    )
    assert np.isfinite(stats).all() and not np.any(stats[:, 13:15])
    return (stats, paths) if trace else stats


def scores(src, mid, params, singles, b, days):
    x = batch(src, params, b)
    assert len(src.days) - src.lo(b) == days
    result = {
        k: x[:, a.NAMES.index(k)]
        for k in ("gain", "dd", "win", "sharpe", "n", "extended", "split_sales", "top3")
    }
    result["base"] = score.value(x, days)
    for k, t, mode in (
        ("late", src, "joint_late"),
        ("mid", mid, "fiveKnown"),
        ("hard", src, "hard"),
        ("down", sensitivity.alter(src, -5), "matched"),
        ("up", sensitivity.alter(src, 5), "matched"),
    ):
        z = batch(t, params, b, mode)
        result[k] = score.value(z, days)
        result[k + "_gain"] = z[:, 0]
    ev = a.faults(src.t)
    low = np.full(len(x), np.inf)
    worst = low.copy()
    delta = low.copy()
    dd = np.zeros(len(x))
    count = np.zeros(len(x), np.int32)
    ref = (
        singles[(singles.tag == "L45_U") & (singles.start == b)]
        .set_index("buy")
        .gain.to_dict()
    )
    start = monotonic()
    for j, i in enumerate(omission.cards(src, b)):
        ev[i, 0] = -1
        z = batch(src, params, b, ev=ev)
        ev[i, 0] = 0
        gain = z[:, 0]
        diff = gain - ref[src.days[i]]
        count += diff <= 1.0e-9
        np.minimum(delta, diff, out=delta)
        np.minimum(worst, score.value(z, days), out=worst)
        np.minimum(low, gain, out=low)
        np.maximum(dd, z[:, 1], out=dd)
        if j % 25 == 0:
            print("单漏单", b, j + 1, round(monotonic() - start, 1), flush=True)
    result.update(
        worst=worst,
        min_gain=low,
        log_loss=np.log1p(x[:, 0]) - np.log1p(low),
        max_dd=dd,
        min_gap=delta,
        behind=count,
    )
    v = result
    v["grade"] = (
        0.3 * v["base"]
        + 0.2 * v["late"]
        + 0.1 * (v["mid"] + v["hard"])
        + 0.15 * np.minimum(v["down"], v["up"])
        + 0.15 * worst
    )
    return pd.DataFrame(v)


def flags(combined):
    summary = storage.get("omission", "summary")
    more = True
    tail = True
    for b, h, _ in PERIODS:
        comp = summary[
            (summary.tag == "L45_U") & (summary.degree == 1) & (summary.start == b)
        ].iloc[0]
        more = more & (combined[h + "_gain"] > comp.base + 1.0e-9)
        tail = tail & (combined[h + "_log_loss"] < comp.loss - 1.0e-9)
    same = combined.leader == combined.brk
    smooth = (combined.power <= 40) & (combined.width >= 20)
    best = (combined.reg_min_gap > 1.0e-9) & (combined.auc_min_gap > 1.0e-9)
    return dict(
        all=np.ones(len(combined), bool),
        same=same,
        soft=smooth,
        simple=same & smooth,
        hold=same & smooth & more,
        loss=same & smooth & more & tail,
        always=same & smooth & best,
        safe=best & smooth,
        better=more & tail,
    )


def run(data, raw):
    inputs.check()
    src = c.strict(data)
    mid = next(t for k, t, _, _ in pressure.extra(src, raw) if k == "middle5")
    plans = catalog.read()
    g = grid()
    pars = books(g, plans)
    singles = storage.get("omission", "singles")
    combined = pd.concat(
        [g]
        + [
            scores(src, mid, pars, singles, b, n).add_prefix(h + "_")
            for b, h, n in PERIODS
        ],
        axis=1,
    )
    combined["grade"] = 0.4 * combined.reg_grade + 0.6 * combined.auc_grade
    combined["row"] = combined.index
    groups = []
    top = []
    for k, flag in flags(combined).items():
        d = combined[flag].sort_values(["grade", "row"], ascending=[False, True])
        groups.append(
            dict(
                group=k,
                n=len(d),
                median=d.grade.median(),
                q90=d.grade.quantile(0.9),
                best=d.grade.max(),
                top_reg=d.reg_gain.max(),
                top_auc=d.auc_gain.max(),
            )
        )
        if len(d):
            top.append(d.head(5).assign(group=k, rank=range(1, min(len(d), 5) + 1)))
    # 从逐信号日建账的明细模式再核一次最优行及随机位置，覆盖两种不同参数分支。
    best = pd.concat(top, ignore_index=True)
    selected = set(best.row) | set(range(0, len(g), 1307))
    for j in sorted(selected):
        q = combined.iloc[j]
        p = schedule(src, q, plans)
        for b, h, _ in PERIODS:
            stat = a.run(src, p, b)[0]
            for k in ("gain", "win", "dd", "sharpe", "n", "extended", "top3"):
                assert abs(stat[k] - q[h + "_" + k]) < 1.0e-8
    return dict(summary=pd.DataFrame(groups), leaders=best, grid=combined)
