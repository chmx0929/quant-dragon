"""分开记录入选结构、局部参数分布与去掉弱质换仓的收益。"""

from __future__ import annotations

from hashlib import sha256
from time import monotonic

import numpy as np
import pandas as pd

from . import batch, grid, localtest
from . import engine as e
from . import extension as ex
from . import rules as r
from .inputs import FIRST, check


def decide(group, window, data, pack):
    start, cut = grid.WINDOWS[window]
    modes = grid.PAST if window == "past" else grid.MODES
    x = grid.through(data, start, cut)
    lo = x.lo(start)
    n = len(x.days) - lo
    best, ok, raw, scores, scene = grid.robust(x, start, pack, "KK4", modes, True)
    ax, continuous = ex.axes(group)
    smooth, lower = localtest.neighbors(group, raw, (ax, continuous))
    ref = grid.calculate(
        x, lo, batch.encode(list(r.OLD.values()) + [ex.anchor()]), "matched"
    )
    beats = {k: grid.beat(best, t) for k, t in zip([*r.OLD, "D10"], ref, strict=True)}
    v, f, ix = pack
    a = v[ix[:, 0]]
    b = v[ix[:, 1]]
    w = f[ix[:, 2]]
    enough = (w[:, 1:3].min(1) >= 25) & (w[:, 1:3].max(1) <= 75)
    age = (a[:, 3] != b[:, 3]) & (a[:, 3] != 6) & (b[:, 3] != 6)
    clean = enough & age & grid.okclean(best)
    reduced = (
        clean
        & (a[:, 28] <= 100)
        & ((a[:, 21] == 625) | (a[:, 21] < 63))
        & (best[:, 6] <= ref[2, 6] + 0.02)
    )
    cash = (best[:, 14] >= 3) & (best[:, 15] >= 1) & (best[:, 16] >= 1)
    changed = (best[:, 15] >= 1) & (best[:, 16] >= 1)
    busy = (best[:, 14] >= 5) & (best[:, 15] >= 2) & (best[:, 16] >= 2)
    plain = a[:, 20] == 0
    main = grid.value(best, n)
    dd = np.max(np.array(scene)[:, :, 1], axis=0)
    floor = np.min(np.array(scene)[:, :, 0], axis=0)
    masks = dict(
        any=True,
        clock=age & enough,
        serial=age & plain & enough,
        cash=age & enough & cash,
        clean=clean,
        clean_serial=clean & plain,
        clean_cash=clean & cash,
        clean_busy=clean & busy,
        active=age & changed,
        reduced=reduced,
        reduced_cash=reduced & cash,
        reduced_serial=reduced & plain,
    )
    rows = []
    summary = []
    effects = []
    points = []
    tops = []
    base = dict(group=group, window=window)

    def row(i):
        return dict(
            **base,
            idx=i,
            raw=raw[i],
            smoothed=smooth[i],
            low=lower[i],
            floor=floor[i],
            worst_dd=dd[i],
            **dict(zip(e.FIELDS, best[i], strict=True)),
            **{"vs_" + m: v[i] for m, v in zip(modes, scores, strict=True)},
        )

    for key, mask in masks.items():
        mask = ok & mask
        if not mask.any():
            continue
        summary.append(
            dict(
                **base,
                kind=key,
                n=mask.sum(),
                med_gain=np.median(best[mask, 0]),
                med_sr=np.median(best[mask, 4]),
                gain=best[mask, 0].max(),
                sharpe=best[mask, 4].max(),
                min_dd=best[mask, 1].min(),
                **{"beat_" + k: (hit & mask).sum() for k, hit in beats.items()},
            )
        )
        for how, s in (
            ("middle", smooth),
            ("peak", raw),
            ("low", lower),
            ("gain", best[:, 0]),
            ("main", main),
            ("sharpe", best[:, 4]),
            ("resilience", floor / (dd + 0.05)),
            ("stress", scores[-1]),
        ):
            i = np.argmax(np.where(mask, s, -np.inf))
            rows.append(dict(kind=key, how=how, **row(i)))
            if (
                window == "post"
                and key in ("reduced", "reduced_cash", "reduced_serial", "clean_busy")
                and how in ("middle", "low", "main", "resilience")
            ):
                where = np.flatnonzero(mask)
                for rank, i in enumerate(
                    where[np.argsort(-s[where], kind="stable")[:10]]
                ):
                    tops.append(dict(kind=key, how=how, rank=rank, **row(i)))
    shape = tuple(map(len, ax.values()))
    cube = np.column_stack([best, scene[-1][:, 0], scene[-1][:, 1]]).reshape(*shape, -1)
    if window == "post":
        for col, opts in ax.items():
            if len(opts) > 100:
                continue
            cols = np.moveaxis(cube, list(ax).index(col), 0).reshape(
                len(opts), -1, cube.shape[-1]
            )
            for k, vv in zip(opts, cols, strict=True):
                points.append(
                    dict(
                        **base,
                        key=col,
                        level=k,
                        n=len(vv),
                        gain=np.median(vv[:, 0]),
                        win=np.median(vv[:, 2]),
                        dd=np.median(vv[:, 1]),
                        sharpe=np.median(vv[:, 4]),
                        top3=np.median(vv[:, 9]),
                        t6=np.median(vv[:, 10]),
                        stress=np.median(vv[:, -2]),
                        stress_dd=np.median(vv[:, -1]),
                    )
                )

    def effect(key, x, y):
        dif = (x - y).reshape(-1, cube.shape[-1])
        effects.append(
            dict(
                **base,
                change=key,
                n=len(dif),
                changed=(abs(dif[:, 0]) > 1e-9).sum(),
                gain=(dif[:, 0] > 1e-9).sum(),
                sharpe=(dif[:, 4] > 1e-9).sum(),
                win=(dif[:, 2] > 1e-9).sum(),
                risk=(dif[:, 1] < -1e-9).sum(),
                stress=(dif[:, -2] > 1e-9).sum(),
                safe=(dif[:, -1] < -1e-9).sum(),
                ret=np.median(dif[:, 0]),
                sr=np.median(dif[:, 4]),
                pressure=np.median(dif[:, -2]),
            )
        )

    for u, v in [
        ("extend", "base"),
        ("serial", "extend"),
        ("both", "serial"),
        ("half", "serial"),
        ("half", "base"),
        ("half", "both"),
        ("half", "extend"),
    ]:
        if u in ax["kind"] and v in ax["kind"]:
            effect(u + "-" + v, cube[ax["kind"].index(u)], cube[ax["kind"].index(v)])
    if group == "days":
        for extra in range(1, 6):
            effect(
                "extra_" + str(extra), cube[1:, :, :, :, extra], cube[1:, :, :, :, 0]
            )
        for x0 in (0, 2):
            effect("both-vs-" + str(x0), cube[1:, :, 1], cube[1:, :, x0])
    if group == "terms":
        effect("parts-drift", cube[:, :, :, :, :, :, 1], cube[:, :, :, :, :, :, 0])
    digest = sha256(
        np.round(np.column_stack([best, raw, smooth, lower, scores.T]), 10)
        .astype("<f8")
        .tobytes()
    ).hexdigest()
    return (
        rows,
        summary,
        effects,
        points,
        tops,
        [dict(**base, days=n, positions=len(ok), eligible=ok.sum(), digest=digest)],
    )


def run(data, groups=ex.EXTS):
    check()
    tables = {
        "peaks": [],
        "summary": [],
        "effects": [],
        "axes": [],
        "top": [],
        "size": [],
    }
    start = monotonic()
    for group in groups:
        args = ex.setup(group)
        for window in grid.WINDOWS:
            for k, rows in zip(tables, decide(group, window, data, args), strict=True):
                tables[k] += rows
        print(group, len(args[2]), round(monotonic() - start, 2), flush=True)
    return {k: pd.DataFrame(v) for k, v in tables.items() if v}


def policies(tables):
    v = tables["peaks"]
    out = {}
    for group in v.group.unique():
        for kind in ("clock", "serial", "cash", "active"):
            y = v[
                (v.group == group) & (v.kind == kind) & (v.how == "middle")
            ].set_index("window")
            plan = {
                z: ex.recover(group, int(y.at[k, "idx"]))
                for k, z in grid.PERIOD.items()
                if k in y.index
            }
            if len(plan) != 3:
                continue
            stem = f"ext_{group}_{kind}"
            out[stem + "_freeze"] = plan[FIRST]
            out[stem + "_walk"] = plan
    return out
