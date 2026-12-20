"""7 种模板等范围扫描成交、仓位和持有。存放参数索引，避免 31 万个每日计划驻留。"""

from __future__ import annotations
from itertools import product
from copy import copy
import numpy as np
import pandas as pd

from research.auction_v4_20261219.reoffer import policy
from research.auction_v4_20261219.exposure import stock
from .signals import adapt, exposure, MAIN, G, R, B
from .focus import TARGETS, series
from .grid import Scan

NAMES = (
    "strategy discount bp wait leader other trail length target slope reserve".split()
)
SALES = [(0, 0), *product((10, 25, 40), (1, 2, 3))]
HOLD = list(product((5, 6, 7), (3, 4, 5), (2, 3, 4)))
SIZE = [
    *product((10, 14, 20), (3, 4, 5), (0.25, 0.5, 0.75), (0.95, 1.0)),
    (14, 4, 0.0, 0.95),
    (14, 4, 0.0, 1.0),
]
GROUP = NAMES[:7]


def precompute(u):
    info = []
    rules = np.array([policy(*s) for s in SALES], float)
    templates = []
    key = {}
    ids = []
    states = []
    ranges = {}
    for index, (name, (gate, _, keep, *_)) in enumerate(TARGETS.items()):
        states.append(series(u, name))
        original = u.books[gate]
        for disc, (bp, ttl), hold, size in product((0, 10, 25), SALES, HOLD, SIZE):
            identity = (gate, disc, *size)
            if identity not in key:
                length, target, slope, reserve = size
                if (gate, length) not in ranges:
                    ranges[gate, length] = stock(original, length)[0].atr.to_numpy()
                adjusted = exposure(ranges[gate, length], target, slope, reserve)
                p = original.p.copy()
                p[:, 1] -= disc
                p[:, 5:7] *= adjusted[:, None]
                key[identity] = len(templates)
                templates.append(p)
            ids.append((key[identity], index, keep, SALES.index((bp, ttl)), *hold))
            info.append((name, disc, bp, ttl, *hold, *size))
    assert len(ids) == 317520
    meta = pd.DataFrame(info, columns=NAMES)
    return (
        meta,
        np.asarray(templates),
        np.asarray(states, float),
        np.array(ids, dtype=np.int32),
        rules,
    )


def variant(u, row):
    from .signals import factor

    gate, _, keep, *_ = TARGETS[row.strategy]
    b = copy(u.books[gate])
    b.p = b.p.copy()
    side = b.p[:, 0]
    b.p[side > 0, 2] = int(row.leader)
    b.p[side < 0, 2] = int(row.other)
    b.p[side < 0, 3] = int(row.trail)
    k = factor(b, int(row.length), row.target, row.slope, row.reserve)[0]
    b, (v, _, k) = adapt(b, k, keep, series(u, row.strategy), int(row.discount))
    return b, (v, policy(int(row.bp), int(row.wait)), k)


def label(row):
    return f"{row.strategy}|hold{row.leader}/{row.other}/{row.trail}|buy-{row.discount}|sell+{row.bp}x{row.wait}|TR{row.length}@{row.target:g}x{row.slope:g}|{row.reserve:g}"


class Expanded(Scan):
    def __init__(self, u):
        super().__init__(u, precompute(u))
        m = self.meta
        self.is_base = (
            (m.leader == 6)
            & (m.other == 4)
            & (m.trail == 3)
            & (m.discount == 0)
            & (m.bp == 25)
            & (m.wait == 2)
        )
        self.center = (
            (m.length == 14) & (m.target == 4) & (m.slope == 0.5) & (m.reserve == 1.0)
        )
        self.baseidx = int(m.index[self.is_base & self.center & m.strategy.eq(B)][0])

    def row(self, idx):
        return variant(self.u, self.meta.loc[idx])

    def pick(self, start=G, stop=20250101):
        v = [
            self.evaluate(start, stop, k).score.to_numpy()
            for k in ("matched", "direct")
        ]
        mild = np.minimum(*(x - x[self.baseidx] for x in v))
        factors = self.meta.copy()
        factors["delta"] = mild
        h = factors[factors.slope > 0].groupby(GROUP, sort=False)
        table = h.delta.agg(n="size", median="median", high="max", low="min")
        assert table.n.eq(54).all()
        table["q25"] = h.delta.quantile(0.25)
        table["agg"] = ((table["median"] + table.q25) * 0.5).round(11)
        cand = factors[self.center].reset_index().set_index(GROUP)
        table["center"] = cand.delta
        table["id"] = cand["index"]
        table = table.reset_index()
        table["distance"] = sum(
            (table[k] - goal).abs() / scale
            for k, goal, scale in [
                ("discount", 0, 10),
                ("bp", 25, 15),
                ("wait", 2, 1),
                ("leader", 6, 1),
                ("other", 4, 1),
                ("trail", 3, 1),
            ]
        )
        return table.sort_values(
            ["agg", "distance", "id"], ascending=[False, True, True]
        ).reset_index(drop=True)

    def test(self):
        from research.board_v4_20261220.accounts import brief
        from .focus import candidate

        rng = np.random.default_rng(12202026)
        for key, v in self.results.items():
            if key[0] not in (MAIN, G, R):
                continue
            for j in self.meta.index[self.is_base & self.center]:
                a = candidate(self.u, self.meta.loc[j].strategy)
                b = self.row(j)
                np.testing.assert_allclose(a[1][0].p, b[1][0].p, atol=1e-12)
                assert tuple(a[1][1]) == tuple(b[1][1])
            cols = ["n", "w", "win", "gain", "dd", "score"]
            selected = np.unique(
                np.r_[
                    self.meta.index[self.is_base & self.center],
                    v.score.idxmax(),
                    rng.choice(len(v), 42),
                ]
            )
            for ix in selected:
                r = brief(self.row(ix), key[0], key[2], key[1] or None)
                np.testing.assert_allclose(
                    v.loc[ix, cols].to_numpy(),
                    [r[k] for k in cols],
                    rtol=1e-11,
                    atol=1e-11,
                )
