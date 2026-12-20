"""只在两侧都已空仓时切分资金期间，对照相同调拨次数下真实信号的次序。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import metrics

from . import allocation as al
from . import basis as b
from . import portfolio as po
from . import rotation as rt

SEED = 2026122004
SIZE = 50000


def reconstruct(g, x, y):
    """复位次日开始，直到下次复位的前一晚。即使次日未成交也保留原记录。"""
    d = np.flatnonzero(g.reset.to_numpy())
    start = d - 1
    end = np.r_[d[1:] - 1, len(x) - 1]
    target = g.target.to_numpy()[start]
    assert np.all(g.held.to_numpy()[start] == 0)
    assert np.all(g.orders.to_numpy()[start] > 0)
    assert g.nav.iloc[start[0]] == 1.0
    r = x[end, 0] / x[start, 0]
    s = y[end, 0] / y[start, 0]
    y0 = g.nav.to_numpy()[end] / g.nav.to_numpy()[start]
    np.testing.assert_allclose(y0, target * r + (1 - target) * s, atol=1.0e-10)
    np.testing.assert_allclose(y0.prod(), g.nav.iloc[-1], atol=1.0e-9)
    bought = np.r_[0, g.bought.cumsum()]
    return pd.DataFrame(
        dict(
            signal=g.index[start],
            first=g.index[d],
            last=g.index[end],
            target=target,
            buys=bought[end + 1] - bought[d],
            left=r - 1,
            right=s - 1,
            total=y0 - 1,
            earned=np.log(y0),
            equal=np.log((r + s) * 0.5),
            difference=np.log(y0 / ((r + s) * 0.5)),
            vs_mean=np.log(y0 / (target.mean() * r + (1 - target.mean()) * s)),
        )
    )


def shuffle(frame):
    """日内或持仓期间不转账。打乱只在已完成回放上进行，不用来下单。"""
    w = frame.target.to_numpy()
    left = frame.left.to_numpy()
    r = frame.right.to_numpy()
    year = frame.signal.to_numpy() // 10000
    actual = frame.earned.sum()
    rng = np.random.default_rng(SEED)
    by_year = np.broadcast_to(w, (SIZE, len(w))).copy()
    for h in np.unique(year):
        same = year == h
        by_year[:, same] = rng.permuted(by_year[:, same], axis=1)
    for name, t in (
        ("rotate", np.stack([np.roll(w, i) for i in range(len(w))])),
        ("mix", rng.permuted(np.broadcast_to(w, (SIZE, len(w))), axis=1)),
        ("year", by_year),
    ):
        np.testing.assert_allclose(t.sum(axis=1), w.sum())
        dist = np.log1p(t * left + (1 - t) * r).sum(axis=1)
        yield dict(
            kind=name,
            resets=len(w),
            draws=len(t),
            left_mean=w.mean(),
            moves=int((np.abs(w[1:] - w[:-1]) > 0.1).sum()),
            active=(w == 0.75).sum(),
            gain=np.expm1(actual),
            not_worse=(dist >= actual - 1.0e-11).mean(),
            p025=np.expm1(np.quantile(dist, 0.025)),
            median=np.expm1(np.median(dist)),
            p975=np.expm1(np.quantile(dist, 0.975)),
        )


def study(a, f, opts, methods):
    cycles = []
    null = []
    fixed = []
    for tag, series in methods.items():
        for mode in ("matched", "joint", "direct", "late", "five"):
            for start in (b.G, b.MAIN, b.R):
                if start != b.G and mode not in ("matched", "joint"):
                    continue
                pair = rt.describe(opts, series)
                x, y, n = al.getpaths(a.tape, pair, start, mode)
                g, observed, blocks = rt.view(a, f, opts, series, start, mode)
                assert n == blocks == 0
                period = reconstruct(g, x, y)
                labels = dict(tag=tag, origin=start, mode=mode)
                cycles.append(period.assign(**labels))
                if start == b.G:
                    null.extend(dict(**labels, **row) for row in shuffle(period))
                for label, w in (
                    ("switch", None),
                    ("low", 0.25),
                    ("equal", 0.5),
                    ("high", 0.75),
                    ("after_mean", period.target.mean()),
                ):
                    target = (
                        g.target.to_numpy().copy() if w is None else np.full(len(g), w)
                    )
                    z, v = po.assemble(x, y, target, True)
                    if w is None:
                        np.testing.assert_allclose(v, observed, atol=1.0e-10)
                    else:
                        np.testing.assert_allclose(
                            np.log1p(v[0]),
                            np.log1p(w * period.left + (1 - w) * period.right).sum(),
                            atol=1.0e-10,
                        )
                    joined = pd.DataFrame(z, index=g.index, columns=po.DAYS)
                    for row in metrics.years(joined):
                        fixed.append(dict(**labels, policy=label, weight=w, **row))
    return dict(
        cycles=pd.concat(cycles, ignore_index=True),
        cycle_shuffle=pd.DataFrame(null),
        cycle_rates=pd.DataFrame(fixed),
    )
