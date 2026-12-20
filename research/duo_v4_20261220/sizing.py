"""替换市场门与风险预算的交叉试验，以及要求两侧都有足够本金的分散对照。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product

import numpy as np
import pandas as pd
from numba import njit, prange

from research.multi_v4_20261220 import priority, tilts

from . import basis as b
from . import kernel as h
from . import surface as su

PIN = "0d6f95db7bef31e59951e7a1bde88073266b3982a86fe863bc31fc81f93a960e"


def templates(q, f):
    r = {
        name: q[name]
        for name in ("W", "K", "G", "S", "D2", "A", "Safety", "v4", "Amount")
    }
    for i, name in enumerate(("flat", "14", "10", "5", "invTR", "down", "sigma")):
        if i != 2:
            r["K" + name] = q["W"]._replace(weight=i)
    for i, name in enumerate(("flat", "14", "10", "5")):
        for factor, short in (
            ("gapmin40", "gap"),
            ("amount", "amt"),
            ("marketAmt60", "broad"),
        ):
            if i == 3 and factor == "amount":
                continue
            r["K" + name + short] = tilts.apply(
                q["W"]._replace(weight=i), tilts.series(f).index((factor, 1, 0.30)), f
            )
    for g, tag in ((0, "D"), (4, "S")):
        for key, word in (
            ("amount", "amt"),
            ("gapmin40", "gap"),
            ("marketAmt60", "broad"),
        ):
            if g == 4 and key != "amount":
                continue
            r[tag + word] = tilts.apply(
                q["D2"]._replace(gate=g), tilts.series(f).index((key, 1, 0.30)), f
            )
    for name in ("K", "G"):
        t0 = q[name]
        x = 3 if name == "K" else 1
        factor = "amount" if name == "K" else "gapmin40"
        for val in (0.15, 0.45):
            r[name + str(int(val * 100))] = tilts.apply(
                t0._replace(weight=x), tilts.series(f).index((factor, 1, val)), f
            )
    r["mature"] = q["W"]._replace(gate=2)
    r["Dfixed"] = q["D2"]._replace(weight=0)
    assert len(set((v.gate, v.weight) for v in r.values())) == len(r)
    return r


def shapes(picks, q, window):
    fixed = set(
        (*p, 2) for p in product((0, 20), (0, 20), (6,), (3, 4), (2, 3), (25, 40))
    )
    for k in b.FRONT:
        fixed.add(b.shape(q[k]))
    for row in picks[
        picks.window.eq(window) & picks.kind.str.startswith("group")
    ].itertuples():
        fixed.update((b.QUOTES[row.left % b.N], b.QUOTES[row.right % b.N]))
    return sorted(fixed)


def new_rules(q, f, picks, window):
    use = templates(q, f)
    terms = shapes(picks, q, window)
    rules = [b.change(r, p) for r in use.values() for p in terms]
    return rules, list(use), len(terms)


def emit(output, rules, idx, grid, window, kind, score, near, diverse):
    if idx is None:
        return
    i, j, k = idx
    for leg, n in enumerate((i, j)):
        output.append(
            dict(
                grid=grid,
                window=window,
                kind=kind,
                ix=n,
                leg=leg,
                share=b.SHARES[k],
                score=score[idx],
                near=near[idx],
                diverse=bool(diverse[i, j]),
                **rules[n]._asdict(),
            )
        )


def filtered(x, diverse):
    valid = su.top(x[:, :, 2:-2], diverse)
    return (*valid[:2], valid[2] + 2) if valid else None


@njit(cache=True, parallel=True)
def minimum(accum, vals, ids, ok, base):
    # 同口径原 W 为参照，回撤按正数计，胜率取合并后的已平仓胜率。
    m = vals[ids[base], ids[base], 4]
    z = 0.65 * m[3] + 1.5 * m[4] - 3.0 * m[2]
    for i in prange(len(ids)):
        a = ids[i]
        for j in range(len(ids)):
            c = ids[j]
            for k in range(vals.shape[2]):
                v = vals[a, c, k]
                val = 0.65 * v[3] + 1.5 * v[4] - 3.0 * v[2] - z
                accum[i, j, k] = min(accum[i, j, k], val if ok[a, c] else -1e6)


def solve(a, rules, kind, windows, rows, log, *, pressure=False):
    t, book = b.block(a, rules)
    ref = rules.index(b.REF["W"])
    m = len(book)
    n0 = np.empty((m, 0), np.int32)
    if pressure:
        floor = np.full((m, m, 9), 1e6)
        nb = (
            su.neighborhood(tuple(map(len, su.TICKS)), len(b.FRONT))
            if kind == "primary"
            else n0
        )
        main = None
    for window in windows:
        v, s = b.train(t, window)
        prior = np.zeros((m, m, 9))
        worst = np.full_like(prior, 1e6)
        for mode in (*b.MODES, "joint") if pressure and window == "reg" else b.MODES:
            raw, ix, months = h.pool(v, book, s, mode)
            vals, diff, ok = h.pairs(raw, months, len(v.day) - s, b.SHARES)
            if mode == "matched":
                diverse = diff[ix[:, None], ix[None, :]]
                if pressure and window == "reg":
                    main = diverse
                peaks = su.extremes(vals, ix)
            log.append(
                dict(
                    grid=kind,
                    window=window,
                    mode=mode,
                    accounts=m,
                    unique=len(raw),
                    first=v.day[s],
                    last=v.day[-1],
                    locations=m * (m - 1) // 2 * 9,
                    sha256=su.fingerprint(vals, ix, diff, ok),
                )
            )
            if pressure:
                minimum(floor, vals, ix, ok, ref)
            if mode in b.MODES:
                su.update(prior, worst, ok, vals, ix, vals[ix[ref], ix[ref], 4, 0])
            del vals
        prior *= 0.4 / 3
        prior += 0.6 * worst
        del worst
        if pressure:
            if window == "reg":
                near = su.smooth(prior, nb)
                emit(
                    rows,
                    rules,
                    filtered(near, diverse),
                    kind,
                    window,
                    "funded",
                    prior,
                    near,
                    diverse,
                )
                del near
            assert main is not None
            if window in ("reg", "recent"):
                near = su.smooth(floor, nb)
                label = "all" if window == "recent" else "main"
                emit(
                    rows,
                    rules,
                    filtered(near, main),
                    kind,
                    window,
                    "pressure_" + label,
                    floor,
                    near,
                    main,
                )
                emit(
                    rows,
                    rules,
                    su.top(near),
                    kind,
                    window,
                    "relaxed_" + label,
                    floor,
                    near,
                    main,
                )
                del near
        else:
            near = su.smooth(prior, n0)
            for label, idx in (
                ("balanced", su.top(near)),
                ("diverse", su.top(near, diverse)),
                ("funded", filtered(near, diverse)),
            ):
                emit(rows, rules, idx, kind, window, label, prior, near, diverse)
            for j, desc in enumerate(("peak_score", "peak_gain", "min_dd", "peak_sr")):
                idx = tuple(map(int, peaks[peaks[:, j, 0].argmax(), j, 1:]))
                emit(rows, rules, idx, kind, window, desc, prior, near, diverse)
            del near
        del prior
        print(kind, window, m, flush=True)


def unpack(df):
    result = {}
    for (grid, window, kind), group in df.groupby(
        ["grid", "window", "kind"], sort=False
    ):
        assert list(group.leg) == [0, 1]
        rules = [
            priority.view([getattr(r, k) for k in b.Rule._fields])
            for r in group.itertuples()
        ]
        result[grid, window, kind] = b.Pair(*rules, float(group.share.iloc[0]))
    return result


def choices(df):
    opts = {}
    vals = unpack(df)
    for (grid, window, kind), value in vals.items():
        if window in ("recent", "reg"):
            if grid == "robust" and kind == "funded":
                continue
            opts[grid + "_" + kind] = value
    for label in ("balanced", "diverse", "funded"):
        group = {
            w: vals["size", w, label] for w in b.EFFECTIVE if ("size", w, label) in vals
        }
        if group.keys() == b.EFFECTIVE.keys():
            opts["size_rolling_" + label] = b.rolling(group)
            opts["size_frozen_" + label] = b.rolling(group, True)
    return opts


def run(a, f, q, picks):
    assert (
        sha256(
            (b.HERE / "SIZING_PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    log = []
    rows = []
    lex = []
    for w in (*b.EFFECTIVE, "reg"):
        rules, names, width = new_rules(q, f, picks, w)
        assert len(rules) == len(set(rules))
        lex.extend(
            dict(window=w, family=names[i // width], ix=i, **r._asdict())
            for i, r in enumerate(rules)
        )
        solve(a, rules, "size", [w], rows, log)
    reg = unpack(pd.DataFrame(rows))
    # 只使用已经写下的原模板和本试验入选的静态买卖规则。一次只变历史或基础额可在报告的扰动表查到。
    raw = list(q[k] for k in b.FRONT)
    for row in picks[
        picks.window.eq("reg") & picks.kind.str.startswith("group")
    ].itertuples():
        p = su.from_row(row, b.design(q))
        raw.extend([p.left, p.right])
    for label in ("balanced", "diverse", "funded"):
        x = reg["size", "reg", label]
        raw.extend([x.left, x.right])
    history = list(
        dict.fromkeys(
            r._replace(base=z, record=keep)
            for r in raw
            for z, keep in product((0.375, 0.5), (0, 6, 12, 18))
        )
    )
    solve(a, history, "memory", ["reg"], rows, log)
    for typ, book in (("primary", b.design(q)), ("robust", rules)):
        solve(a, book, typ, ["reg", "long", "recent"], rows, log, pressure=True)
    return dict(
        size_picks=pd.DataFrame(rows),
        size_log=pd.DataFrame(log),
        size_lexicon=pd.DataFrame(lex),
    )
