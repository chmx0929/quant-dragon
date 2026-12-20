"""较快一侧完整卖完可以接下一单。新股候选、突破原理和资金冻结时点都不变。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd

from . import design as d
from . import expand, fast, grid

PIN = "b963bb4cefdb77c05ecea2b7b3584ad938a21df8716e844cd42eda30dea747cb"
SIDES = ("fastL", "fastR")


def design(arm, quick):
    k, w, g = [d.template(arm, key) for key in d.QUOTES]
    prices = (
        k,
        w,
        g,
        k._replace(leader=60, breakout=0, trail_b=4),
        w._replace(leader=50),
        g._replace(leader=40, breakout=10),
        w._replace(leader=75, breakout=30),
        k._replace(leader=100, breakout=50),
    )
    legs = []
    if quick:
        for r, style, period in product(
            prices, ("standard", "floor", "strong", "once"), (0, 1, 2, 3)
        ):
            p = r._replace(lift=0, wait=0) if style == "floor" else r
            if style == "strong":
                p = p._replace(state=1)
            if style == "once":
                p = p._replace(wait=1)
            if period:
                p = p._replace(life_b=period)
            legs.extend(p._replace(life=m) for m in range(1, 4))
    else:
        sets = (
            {},
            dict(stop=6, lock=8, pull=4),
            dict(first=33, day1=2, time_lift=1),
            dict(first=50, day1=2, time_lift=1),
            dict(first=50, win1=5),
            dict(first=50, win1=1, loss1=1, scaled=1, stop=2),
            dict(first=33, win1=1, loss1=1, scaled=1),
            dict(first=50, win1=8, loss1=4),
            dict(clock=2, start=4, lookback=3, clock_lift=1),
            dict(clock=3, start=4, lookback=3, clock_lift=1),
            dict(
                clock=2,
                start=5,
                lookback=4,
                clock_lift=1,
                first=50,
                day1=2,
                time_lift=1,
            ),
            dict(state=1),
        )
        for p, spec in product(prices, sets):
            legs.extend(p._replace(life=n, **spec) for n in range(5, 10))
    pool = list(dict.fromkeys(legs))
    n = 3 if quick else 5
    assert all(
        d.check(p) and p.life == j % n + (1 if quick else 5) for j, p in enumerate(pool)
    )
    return pool


def fixed():
    out = {}
    for key in d.FAMILY:
        for day in (6, 7):
            p = d.baseline(key, day, 2) if key == "KK" else d.baseline(key, 2, day)
            for w in (0, 25):
                out[f"F_{key}_{day}_{w}"] = d.Pair(
                    p.left, p.right, 50, w * (-1 if key == "KK" else 1)
                )
    return out


def pair(a, b, idx):
    return d.Pair(a[idx[0]], b[idx[1]], *d.WEIGHTS[idx[2]])


def select(key, side, window, m, a, b, t, lo, tr):
    raw, ok = m.merit()
    fast_l = side == "fastL"
    sm, lower = grid.neighbors(
        raw,
        grid.near(len(a), 3 if fast_l else 5),
        grid.near(len(b), 5 if fast_l else 3),
        grid.weights(),
    )
    slow = a if not fast_l else b
    quick = b if not fast_l else a
    sh = (1, len(slow), 1) if fast_l else (len(slow), 1, 1)
    fh = (len(quick), 1, 1) if fast_l else (1, len(quick), 1)
    speed = np.array([v.life for v in quick]).reshape(fh)
    life = np.array([v.life for v in slow]).reshape(sh)
    part = np.array([bool(v.first) for v in slow]).reshape(sh)
    valid = ok & np.array([min(c, 100 - c) - abs(v) >= 25 for c, v in d.WEIGHTS])
    masks = dict(
        all=True,
        main=life != 6,
        retain=life == 6,
        split=part,
        whole=~part,
        away_split=part & (life != 6),
        away_whole=~part & (life != 6),
        day1=speed == 1,
        day2=speed == 2,
        day3=speed == 3,
    )
    keep = {}

    def add(k, score, mask):
        ix = grid.peak(score, mask)
        if ix:
            keep[k] = ix

    for k, u in masks.items():
        add(k, sm, valid & u)
    for k, v in (
        ("peak", raw),
        ("plateau", lower),
        ("gain", m.anchor[:, :, :, 0]),
        ("sharpe", m.anchor[:, :, :, 2]),
    ):
        add(k, v, ok)
        add(k + "_main", v, valid & (life != 6))
    for x, y in product((1, 2, 3), range(5, 10)):
        add(f"d{x}_{y}", sm, valid & (speed == x) & (life == y))
    for h in range(len(d.WEIGHTS)):
        add(f"w{h}", sm, ok & (life != 6) & (np.arange(len(d.WEIGHTS)) == h))
    notes = []
    tests = []
    params = [pair(a, b, loc) for loc in keep.values()]
    choices = [
        (i, n, p)
        for i, c in enumerate(params)
        for n, p in expand.perturb(c)
        if p.left.life >= 1 and p.right.life >= 1
    ]
    all_p = [p for _, _, p in choices]
    scores, v = expand.batch_eval(t, lo, tr, window, key, all_p, m.base)
    for j, (i, name, _) in enumerate(choices):
        tests.append(
            dict(
                window=window,
                family=key,
                side=side,
                proposal=i,
                test=name,
                raw=scores[j],
                **dict(zip(fast.COLUMNS[1:], v[0, j, 1:], strict=True)),
            )
        )
    for i, (kind, ix) in enumerate(keep.items()):
        p = params[i]
        sub = [s for s in tests if s["proposal"] == i]
        np.testing.assert_allclose(sub[0]["raw"], raw[ix], atol=1.0e-10)
        notes.append(
            dict(
                window=window,
                family=key,
                side=side,
                proposal=i,
                kind=kind,
                idx_a=ix[0],
                idx_b=ix[1],
                weight=ix[2],
                la=p.left.life,
                lb=p.right.life,
                middle=p.middle,
                shift=p.shift,
                raw=raw[ix],
                smooth=sm[ix],
                low=lower[ix],
                neighbors=np.mean([s["raw"] for s in sub]),
                bottom=min(s["raw"] for s in sub),
                **dict(zip(fast.COLUMNS[1:], m.anchor[ix], strict=True)),
            )
        )
    return notes, tests


def run(t):
    from . import compact as co

    d.verify("FAST_PLAN.md", PIN)
    started = monotonic()
    pools = {(arm, f): design(arm, f) for arm, f in product(range(3), [True, False])}
    catalog = [
        dict(idx=j, fast=int(quick), **r._asdict())
        for (_, quick), pool in pools.items()
        for j, r in enumerate(pool)
    ]
    cases = []
    rows = []
    tests = []
    cutoff = []
    for window in d.DATES:
        z, lo = d.b.train(t, window)
        tr = d.atr(z)
        for key, (i, j) in d.FAMILY.items():
            for side in SIDES:
                a, b = pools[i, side == "fastL"], pools[j, side == "fastR"]
                book = np.array(a + b, float)
                m = grid.Matrix()
                for stage, mode, event in grid.scopes(z, lo, tr, window):
                    basic = grid.reference(z, lo, key, mode, event, tr)
                    batch = fast.batch(z, book, lo, mode, event, tr)
                    v = fast.grid(batch, np.arange(len(a)), len(a) + np.arange(len(b)))
                    diff = m.add(v, basic, batch.days)
                    cases.append(
                        dict(
                            window=window,
                            family=key,
                            side=side,
                            mode=stage,
                            actual=mode,
                            left=len(a),
                            right=len(b),
                            examined=diff.size,
                            qualified=int(m.ok[-1].sum()),
                            digest=sha256(
                                np.rint(diff * 1.0e8).astype("<i8")
                            ).hexdigest(),
                        )
                    )
                    del v, batch
                r, log = select(key, side, window, m, a, b, z, lo, tr)
                del m
                candidates = [
                    pair(a, b, (row["idx_a"], row["idx_b"], row["weight"])) for row in r
                ]
                jobs = co.packs(z, candidates)
                v, idx = co.evaluate(z, lo, jobs, tr)
                ev = np.zeros((len(r), len(z.day), 4), np.int32)
                ir, jr = np.where(idx >= 0)
                ev[ir, lo + idx[ir, jr], 0] = -1
                after = co.evaluate(z, lo, jobs, tr, event=ev)[0]
                for k, row in enumerate(r):
                    np.testing.assert_allclose(v[k, 1], row["gain"], atol=1.0e-10)
                    row.update(
                        share=v[k, -1],
                        after=after[k, 1],
                        after_dd=after[k, 2],
                        after_sharpe=after[k, 5],
                    )
                rows.extend(r)
                tests.extend(log)
        print(window, round(monotonic() - started, 1), "s", flush=True)
    df = pd.DataFrame(rows)
    for (_, _, _), g in df.groupby(["family", "window", "kind"]):
        cutoff.append(g.loc[g.smooth.idxmax()])
    return dict(
        front=df,
        quick=pd.DataFrame(cutoff),
        bank=pd.DataFrame(catalog),
        check=pd.DataFrame(cases),
        shifts=pd.DataFrame(tests),
    ), {"shifts", "bank", "front"}


def policies(frame):
    out = fixed()
    banks = {(i, f): design(i, f) for i, f in product(range(3), (True, False))}
    for key, (a, b) in d.FAMILY.items():
        for kind in (
            "all",
            "main",
            "retain",
            "split",
            "whole",
            "away_split",
            "away_whole",
            "day1",
            "day2",
            "day3",
            "sharpe_main",
            "gain_main",
        ):
            items = {}
            for v in frame[(frame.family == key) & (frame.kind == kind)].itertuples():
                items[v.window] = pair(
                    banks[a, v.side == "fastL"],
                    banks[b, v.side == "fastR"],
                    (v.idx_a, v.idx_b, v.weight),
                )
            if "reg" in items:
                out[f"F_{key}_{kind}"] = items["reg"]
            if set(items) >= d.b.EFFECTIVE.keys():
                out[f"F_{key}_{kind}_walk"] = {
                    day: items[k] for k, day in d.b.EFFECTIVE.items()
                }
    return out
