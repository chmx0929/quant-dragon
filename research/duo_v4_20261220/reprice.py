"""在信号晚统一同股买入折让。另列资金、卖出和报价的逐轴扰动，原报价始终保留。"""

from __future__ import annotations

from dataclasses import replace
from itertools import product

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import audit, blend
from research.multi_v4_20261220.rules import SCENES

from . import allocation
from . import basis as b
from . import portfolio as po

NAMES = (
    "WK",
    "W25",
    "GK",
    "G30",
    "Kpair",
    "size_peak_score",
    "balanced",
    "wide_balanced",
    "peak_sr",
    "size_funded",
    "primary_funded",
    "primary_pressure_all",
)


def uniform(a, p, origin, mode, choose, check=False, *, targets=None):
    # 每次只改第一晚实际同时申报的买单，两侧各自只读到那晚的持股、折让与资格。
    t = a.tape
    lo = t.day.searchsorted(origin)
    clocks = po.clocks(t, p)
    books = [np.repeat(clocks[i], len(t.day), axis=0) for i in (0, 2)]
    assert all(len(z) == len(t.day) for z in books)
    ids = np.arange(len(t.day), dtype=np.int32)
    events = np.zeros((len(t.day), 2), np.int32)
    changes = 0
    dates = {}
    idx = SCENES.index(mode)
    offset = 0
    while True:
        x, y, blocks = po.independent(
            t, books[0], ids, books[1], ids, lo, len(t.day), idx, events, events
        )
        both = np.flatnonzero((x[:, 6] > 0) & (y[:, 6] > 0))
        candidates = both[both >= offset] + lo
        cols = t.leg[candidates]
        u, v = (z[candidates, cols] for z in books)
        different = np.flatnonzero(u != v)
        if not len(different) or choose == "split":
            break
        d = different[0]
        i = candidates[d]
        c = cols[d]
        amount = max(u[d], v[d]) if choose == "strict" else min(u[d], v[d])
        for z in books:
            z[i, c] = amount
        dates[int(t.day[i])] = int(amount) + (0 if c else 50)
        offset = int(i - lo + 1)
        changes += 1
    weight = np.full(len(x), float(p.share)) if targets is None else targets
    assert weight.shape == (len(x),) and ((weight > 0) & (weight < 1)).all()
    d, res = po.assemble(x, y, weight, p.reset)
    if check:
        assert not blocks
        parts = []
        for r, expected in ((p.left, x), (p.right, y)):
            g, details = audit.slow(a, r, origin, mode, bid_overrides=dates)
            np.testing.assert_allclose(g, expected[:, :20], atol=1e-9)
            parts.append(blend.pack(a, g, details))
        if targets is None:
            joined, lots, _ = blend.combine(*parts, p.share, p.reset)
            np.testing.assert_allclose(joined.nav, d[:, 0], atol=1e-10)
            np.testing.assert_array_equal(joined[["sold", "won"]], d[:, 8:10])
            shared = (lots.pieces > 1).sum()
        else:
            from . import traces

            days = parts[0].path.index
            policy = replace(p, share=dict(zip(days, weight, strict=True)))
            u = traces.shares(parts, policy)
            for field, col in (("nav", 0), ("cash", 1), ("used", 2), ("release", 3)):
                money = (u * np.stack([part.path[field] for part in parts])).sum(axis=0)
                np.testing.assert_allclose(money, d[:, col], atol=1e-10)
            shared = d[:, 18].sum()
        if choose != "split":
            v = parts[0].lots.merge(parts[1].lots, on=["buy", "symbol"])
            assert (v.paid_x == v.paid_y).all() and (v.bid_x == v.bid_y).all()
            assert len(v) == shared
    return dict(
        policy=choose,
        changes=changes,
        blocked=blocks,
        shared=d[:, 18].sum(),
        **allocation.result(res),
    )


def tweaks(p):
    yield p, "center", "both", 0
    for delta in (-0.10, -0.05, -0.01, 0.01, 0.05, 0.10):
        share = round(p.share + delta, 5)
        if 0 < share < 1:
            yield replace(p, share=share), "share", "both", delta
    for arm in ("left", "right", "both"):
        for key, steps in (
            ("la", (-10, -5, -1, 1, 5, 10, 20)),
            ("br", (-10, -5, -1, 1, 5, 10, 20)),
            ("life_l", (-2, -1, 1, 2)),
            ("life_b", (-1, 1, 2)),
            ("trail", (-1, 1)),
            ("lift", (-15, -5, 5, 15)),
            ("wait", (-1, 1)),
            ("record", (-12, -6, -3, 3, 6, 12)),
            ("base", (-0.125, -0.05, 0.05, 0.125)),
            ("cap", (-0.125, -0.0625, 0.0625, 0.125)),
            ("factor", (-0.25, -0.1, 0.1, 0.25)),
        ):
            change = {}
            for step in steps:
                change.clear()
                for k in ("left", "right") if arm == "both" else (arm,):
                    r = getattr(p, k)
                    value = getattr(r, key) + step
                    if value < 0 or (key in ("life_l", "life_b") and value < 1):
                        break
                    change[k] = r._replace(**{key: value})
                else:
                    yield replace(p, **change), key, arm, step


def perturb(a, opts):
    rows = []
    joint = []
    for tag in NAMES:
        p = opts[tag]
        for start, mode in product(
            (b.G, b.MAIN, b.R), ("matched", "direct", "five", "joint", "late")
        ):
            if start != b.G and mode != "matched":
                continue
            for policy in ("split", "strict", "loose"):
                v = uniform(
                    a, p, start, mode, policy, start == b.G and mode == "matched"
                )
                joint.append(dict(tag=tag, origin=start, mode=mode, **v))
            for test, key, arm, value in tweaks(p):
                x, y, n = allocation.getpaths(a.tape, test, start, mode)
                _, z = po.assemble(x, y, np.full(len(x), test.share), True, False)
                rows.append(
                    dict(
                        tag=tag,
                        origin=start,
                        mode=mode,
                        field=key,
                        arm=arm,
                        shift=value,
                        conflicts=n,
                        **allocation.result(z),
                    )
                )
    return dict(unified=pd.DataFrame(joint), neighbors=pd.DataFrame(rows))
