"""限定网格的按期重选、不同口径和一致性比较。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd

from . import batch, grid
from . import engine as e
from . import local as v
from . import rules as r
from .inputs import FIRST, check


def cash_adjacent():
    keys = {w: i for i, w in enumerate(v.cashbook())}
    matches = np.full((len(keys), 6), -1, dtype=np.int32)
    for w, k in keys.items():
        for n in range(6):
            step = 1 if n % 2 else -1
            x = w
            if w.method == 0 and n < 2:
                x = w._replace(a=w.a + step * 5, b=w.b + step * 5)
            elif w.method > 0:
                if n < 2:
                    x = w._replace(a=w.a + step * 5)
                elif n < 4:
                    x = w._replace(b=w.b + step * 5)
                elif w.method in (1, 6, 7, 8):
                    x = w._replace(span=w.span + step)
            if x.a == x.b:
                x = r.Funds(0, x.a, x.a)
            if x != w:
                matches[k, n] = keys.get(x, -1)
    return matches


def neighbors(group, raw, settings=None):
    ax, moves = v.axes(group) if settings is None else settings
    x = raw.reshape(*(len(z) for z in ax.values()))
    total = np.zeros_like(x)
    n = np.zeros_like(x)
    lower = x.copy()
    if group in ("allocation", "funds"):
        ix = cash_adjacent()
        for u in ix.T:
            ok = u >= 0
            total[..., ok] += x[..., u[ok]]
            n[..., ok] += 1
            lower[..., ok] = np.minimum(lower[..., ok], x[..., u[ok]])
    for field in moves:
        j = list(ax).index(field)
        for step in (-1, 1):
            y = np.roll(x, step, axis=j)
            d = np.ones(x.shape[j])
            d[0 if step == 1 else -1] = 0
            m = d.reshape(tuple(len(d) if k == j else 1 for k in range(x.ndim)))
            total += m * y
            n += m
            lower = np.minimum(lower, np.where(m > 0, y, x))
    assert np.all(n > 0)
    return 0.5 * (x + total / n).ravel(), lower.ravel()


def effects(group, window, base, best, scenes):
    ax, moves = v.axes(group)
    shape = tuple(len(z) for z in ax.values())
    info = dict(window=window, base=base, group=group)
    out = []
    z = np.column_stack([best, scenes[-1][:, 0], scenes[-1][:, 1]])
    cube = z.reshape(*shape, -1)

    def one(a, b, key):
        d = (a - b).reshape(-1, z.shape[1])
        return dict(
            **info,
            kind=key,
            n=len(d),
            changed=(np.abs(d[:, 0]) > 1e-9).sum(),
            gain=(d[:, 0] > 1e-9).sum(),
            sharpe=(d[:, 4] > 1e-9).sum(),
            risk=(d[:, 1] < -1e-9).sum(),
            win=(d[:, 2] > 1e-9).sum(),
            median=np.median(d[:, 0]),
            sr=np.median(d[:, 4]),
            mean=np.mean(d[:, 0]),
            stress=(d[:, -2] > 1e-9).sum(),
            lower=(d[:, -1] < -1e-9).sum(),
            pressure=np.median(d[:, -2]),
        )

    idx = ax["kind"]
    for k, j in [
        ("both", "serial"),
        ("part", "serial"),
        ("part", "both"),
        ("both", "fixed"),
        ("extension", "fixed"),
        ("serial", "extension"),
        ("serial", "fixed"),
        ("limited", "both"),
        ("both", "passive"),
        ("both", "early_only"),
        ("halfonly", "serial"),
    ]:
        if k in idx and j in idx:
            out.append(one(cube[idx.index(k)], cube[idx.index(j)], k + "-" + j))
    out.append(one(cube[:, 1], cube[:, 0], "parts-drift"))
    return out


def process(data, base, group, window, args):
    start, cut = grid.WINDOWS[window]
    data = grid.through(data, start, cut)
    modes = grid.PAST if window == "past" else grid.MODES
    best, ok, raw, scenes, results = grid.robust(data, start, args, base, modes, True)
    n = len(data.days) - data.lo(start)
    smooth, lower = neighbors(group, raw)
    info = dict(base=base, window=window, group=group)
    anchors = grid.calculate(
        data, data.lo(start), batch.encode(list(r.OLD.values())), "matched"
    )
    beats = {k: grid.beat(best, basev) for k, basev in zip(r.OLD, anchors, strict=True)}
    sides, weights, ix = args
    w = weights[ix[:, 2]]
    enough = (w[:, 1:3].min(axis=1) >= 25) & (w[:, 1:3].max(axis=1) <= 75)
    a = sides[ix[:, 0], 3]
    b = sides[ix[:, 1], 3]
    new = (a != b) & (a != 6) & (b != 6) & enough
    clean = new & grid.okclean(best)
    meaningful = (best[:, 14] >= 3) & (best[:, 15] >= 2) & (best[:, 16] >= 2)
    serial = (sides[ix[:, 0], 20] == 0) & (sides[ix[:, 1], 20] == 0)
    x = grid.value(best, n)
    pressure = np.array(results)
    floor = pressure[:, :, 0].min(axis=0)
    dd = pressure[:, :, 1].max(axis=0)
    masks = dict(
        any=True,
        center=new,
        cash=meaningful & new,
        clean=clean,
        clean_cash=clean & meaningful,
        serial=serial & new,
        clean_serial=serial & clean,
    )
    picks = []
    summary = []
    tail = []
    adj = []

    def row(i):
        return dict(
            **info,
            idx=i,
            raw=raw[i],
            smoothed=smooth[i],
            low=lower[i],
            floor=floor[i],
            stress_dd=dd[i],
            **dict(zip(e.FIELDS, best[i], strict=True)),
            **{"vs_" + m: v0[i] for m, v0 in zip(modes, scenes, strict=True)},
        )

    for name, mask in masks.items():
        mask = mask & ok
        if not np.any(mask):
            continue
        summary.append(
            dict(
                **info,
                kind=name,
                n=mask.sum(),
                median=np.median(best[mask, 0]),
                maximum=np.max(best[mask, 0]),
                min_dd=np.min(best[mask, 1]),
                max_sharpe=np.max(best[mask, 4]),
                **{"beat_" + k: np.sum(mask & q) for k, q in beats.items()},
            )
        )
        for how, score in (
            ("peak", raw),
            ("middle", smooth),
            ("stable", lower),
            ("gain", best[:, 0]),
            ("sharpe", best[:, 4]),
            ("main", x),
            ("floor", floor),
            ("safety", floor / (dd + 0.05)),
            ("stress", scenes[-1]),
        ):
            i = np.argmax(np.where(mask, score, -np.inf))
            picks.append(dict(kind=name, how=how, **row(i)))
            if (
                window == "post"
                and name in ("clean", "clean_cash", "cash")
                and how in ("middle", "stable", "main", "sharpe", "safety")
            ):
                top = np.flatnonzero(mask)[np.argsort(-score[mask], kind="stable")[:16]]
                for rank, j in enumerate(top):
                    tail.append(dict(kind=name, how=how, rank=rank, **row(j)))
    # 分别汇报单坐标分布，盈利的频数属网格背景，与独立交易机会数量不同。
    ax, moves = v.axes(group)
    for k, values in ax.items():
        if not window == "post" or len(values) > 50:
            continue
        ids = np.arange(len(best)).reshape(*(len(z) for z in ax.values()))
        ids = np.moveaxis(ids, list(ax).index(k), 0).reshape(len(values), -1)
        for label, xids in zip(values, ids, strict=True):
            v0 = best[xids]
            adj.append(
                dict(
                    **info,
                    axis=k,
                    item=label,
                    n=len(xids),
                    gain=np.median(v0[:, 0]),
                    win=np.median(v0[:, 2]),
                    dd=np.median(v0[:, 1]),
                    sharpe=np.median(v0[:, 4]),
                    top=np.median(v0[:, 9]),
                    t6=np.median(v0[:, 10]),
                    stress=np.median(results[-1][xids, 0]),
                    stress_dd=np.median(results[-1][xids, 1]),
                )
            )
    digest = sha256(
        np.round(np.column_stack([best, raw, scenes.T, smooth, lower]), 10)
        .astype("<f8")
        .tobytes()
    ).hexdigest()
    size = dict(**info, n=n, positions=len(ok), eligible=ok.sum(), digest=digest)
    return (
        picks,
        summary,
        tail,
        adj,
        effects(group, window, base, best, results),
        [size],
    )


def run(data, groups=v.GROUPS):
    check()
    tables = {
        "peaks": [],
        "summary": [],
        "top": [],
        "axes": [],
        "effects": [],
        "size": [],
    }
    begin = monotonic()
    for group, base in product(groups, grid.BASES):
        pack = v.setup(base, group)
        for window in grid.WINDOWS:
            for k, rows in zip(
                tables, process(data, base, group, window, pack), strict=True
            ):
                tables[k] += rows
        print(group, base, len(pack[2]), round(monotonic() - begin, 2), flush=True)
    return {k: pd.DataFrame(a) for k, a in tables.items()}


def policies(tables):
    choices = tables["peaks"]
    out = {}
    for base, group, kind in product(
        grid.BASES, choices.group.unique(), ("center", "cash", "serial")
    ):
        src = choices[
            (choices.base == base)
            & (choices.group == group)
            & (choices.kind == kind)
            & (choices.how == "middle")
        ].set_index("window")
        path = {
            dt: v.recover(base, group, src.at[win, "idx"])
            for win, dt in grid.PERIOD.items()
            if win in src.index
        }
        if len(path) != 3:
            continue
        name = f"local_{base}_{group}_{kind}"
        out[name + "_freeze"] = path[FIRST]
        out[name + "_walk"] = path
    return out
