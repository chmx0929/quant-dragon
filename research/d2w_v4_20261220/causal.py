"""从行情行重造 D2 市场信号、当日候选和仓位。另做截断账户和截断全网格训练。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from research.auction_v4_20261219.config import MODES
from research.board_v4_20261220.anchored import short
from research.ladder_v4_20261220 import clock
from research.ladder_v4_20261220.focus import candidate

from .accounts import OUTSIDE, PRINCIPAL
from .designs import MAIN, NS, S, V, codes, decode
from .selection import WINDOWS
from .sweep import Grid, Local, Result, sweep


def prefix(lab, q):
    rows = []
    begin = lab.days.searchsorted(MAIN)
    for k, mode in product(PRINCIPAL, ("matched", "direct")):
        item = q[k]
        b, r, _ = item[1]
        full = b.run(MAIN, r, mode)
        error = 0.0
        pairs = 0
        for t in range(begin, len(lab.days)):
            frozen = short(item, t + 1)[1][0].run(MAIN, r, mode)
            past = full[: len(frozen)]
            if not np.array_equal(past, frozen):
                error = max(error, float(np.max(np.abs(past - frozen))))
                assert error < 1.0e-10
            pairs += len(past)
        rows.append(dict(tag=k, mode=mode, days=len(full), compared=pairs, error=error))
    return pd.DataFrame(rows)


def clock_check(p, lab, q, index):
    u = lab.u
    legacy = {k: candidate(u, k) for k in ("C", "K", "D", "Q")}
    days = clock.timing(p, u, {**legacy, S: q[S], "W": q["W"]})
    x = days["premium_w20_h240"].to_numpy() >= 0.8 - 1.0e-12
    y = days["promotion_w20_h240"].to_numpy() >= 0.8 - 1.0e-12
    mask = x & y
    np.testing.assert_array_equal(mask, lab.mask)
    days["signal_D2"] = mask
    days["date"] = lab.days
    ix = {c: j for j, c in enumerate(p.codes)}
    checked = []
    for i, code in enumerate(days.stock):
        if not code:
            assert not any(
                item[1][0].p[i, 0] for k, item in q.items() if k not in (V, S)
            )
            continue
        j = ix[code]
        sid = int(lab.a.p[i, 0])
        lead = sid > 0
        for k in PRINCIPAL:
            if k not in index and k not in OUTSIDE:
                continue
            alt = k in OUTSIDE
            r = decode(index[k[2:] if alt else k])
            a, (b, rule, _) = q[k]
            terms = b.p[i]
            assert terms[0] == (0 if alt and days.signal_K.iat[i] else sid)
            assert terms[1] == (-50 - r.buy_leader if lead else -r.buy_other)
            assert terms[2] == (r.leader if lead else r.other)
            assert terms[3] == (0 if lead else r.trail)
            assert rule[3] == r.wait and (not r.wait or rule[2] == r.bp)
            z = clock.ratio(p, i, j, r.length, r.target, r.slope)
            amount = round(2500.0 * min(1.25, z) * r.reserve)
            budget = round(
                2500.0 * (amount / 2500.0) * (0.5 if mask[i] and not alt else 1.0)
            )
            assert abs(terms[6] * 10000 - budget) < 1e-8 and terms[5] == 2 * terms[6], (
                k,
                lab.days[i],
                code,
                z,
                budget,
                terms[6],
            )
            checked.append(
                dict(
                    tag=k,
                    day=lab.days[i],
                    code=code,
                    leader=lead,
                    weak=mask[i],
                    skip=terms[0] == 0,
                    mult=amount / 2500.0,
                    full=terms[5],
                    half=terms[6],
                    adjust=terms[1],
                    hold=terms[2],
                    trail=terms[3],
                    bp=r.bp,
                    wait=r.wait,
                )
            )
    return dict(signals=days.reset_index(drop=True), orders=pd.DataFrame(checked))


def training(lab, q, index):
    """物理截去各训练段末日以后的报价，计划和仓位矩阵。保留训练结束时的浮盈亏。"""
    grid = Grid(lab)
    smooth = Local()
    rows = []
    for label, start, end in WINDOWS:
        if not end:
            continue
        lo, hi = lab.days.searchsorted([start, end])
        a = short(q["D2"], hi)[1][0]
        delta = None
        for mode in ("matched", "direct"):
            vals, cnt = sweep(
                a.days,
                a.x.bars,
                lab.a.p[:hi].copy(),
                a.cool,
                a.calm,
                grid.prices,
                grid.offers,
                grid.weights[:hi].copy(),
                lo,
                hi,
                MODES.index(mode),
            )
            result = Result(start, end, mode, vals, cnt)
            full = grid.evaluate(start, end, mode)
            assert np.array_equal(result.counts, full.counts)
            np.testing.assert_array_equal(result.metrics, full.metrics)
            rows.append(
                dict(
                    training=label,
                    mode=mode,
                    first=lab.days[lo],
                    last=lab.days[hi - 1],
                    days=hi - lo,
                    profiles=NS,
                    open_end=int(cnt[:, 2].sum() * len(grid.weights[0])),
                    exact=True,
                )
            )
            delta = (
                result.relative()
                if delta is None
                else np.minimum(delta, result.relative())
            )
            del full, result, cnt, vals
        assert smooth.best(smooth.blur(delta)) == index[label]
        anchor = codes()
        best = max(anchor, key=lambda k: (round(delta.ravel()[anchor[k]], 12), -len(k)))
        assert anchor[best] == index[label + "_fixed"]
    return pd.DataFrame(rows)


def run(p, lab, q, index):
    result = clock_check(p, lab, q, index)
    result["prefix"] = prefix(lab, q)
    result["train_check"] = training(lab, q, index)
    return result
