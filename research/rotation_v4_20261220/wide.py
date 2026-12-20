"""扩展报价、状态和两侧不对称。使用确定种子的低差异序列，每组的前缀样本独立于后验筛选。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd
from scipy.stats import qmc

from . import batch, grid
from . import engine as e
from . import rules as r
from .inputs import FIRST, check

WIDE = 18
WALK = 14
GROUPS = ("independent", "single", "clock", "cash")
SIDES = len(r.Rule._fields)


def seed(base, group):
    return 20261220 + GROUPS.index(group) * 17 + grid.BASES.index(base)


def make(base, group, power):
    """所有阈值和报价在模拟前产生，不使用价格分布、成交状态和胜率选分位点。"""
    bank = r.OLD[base]
    n = 1 << power
    rng = qmc.Sobol(d=71, scramble=True, seed=seed(base, group))
    sample = rng.random_base2(power)
    pos = np.arange(n, dtype=np.int32)

    def pick(j, options):
        v = np.asarray(options, dtype=np.int32)
        return v[(sample[:, j] * len(v)).astype(np.int32)]

    var = group == "cash"
    # 角色不一定固定。只改一侧时摇到该侧，另一边使用传统参数或前次退出时钟。
    change = pick(0, [0, 1])
    weights = np.empty((n, 4), np.int32)
    weights[:, 0] = pick(1, [0, 0, 0, 1, 1, 1, 1, 2, 3, 4, 5, 6, 7, 8, 9])
    weights[:, 1] = pick(
        2,
        [10, 20, 25, 35, 40, 50, 50, 60, 65, 75, 80, 90]
        if var
        else [25, 35, 40, 50, 50, 60, 65, 75],
    )
    weights[:, 2] = np.where(
        weights[:, 0] == 0,
        weights[:, 1],
        np.where(
            sample[:, 3] < 0.5,
            100 - weights[:, 1],
            pick(4, [20, 25, 35, 50, 65, 75, 80]),
        ),
    )
    weights[:, 3] = pick(5, [1, 2, 3, 4, 4, 4, 5, 7, 10, 15, 20])
    out = []
    for i, model in enumerate((bank.left, bank.right)):
        j = 6 + 32 * i
        p = np.tile(np.array(model, np.int32), (n, 1))
        ua = model.arm == 0
        p[:, 1] = pick(
            j,
            [0, 15, 25, 35, 40, 45, 50, 55, 60, 65, 70, 75, 90, 100, 125, 150, 200]
            if var
            else [model.lead] * 3 + [25, 40, 50, 55, 60, 70, 80, 100],
        )
        p[:, 2] = pick(
            j + 1, [model.br] * 3 + [0, 5, 10, 15, 20, 25, 30, 40, 50, 75, 100]
        )
        p[:, 3] = pick(
            j + 2,
            [2, 3, 4, 5, 5, 5, 6, 6, 7, 7, 8, 9, 10]
            if var
            else [3, 4, 4, 5, 5, 5, 6, 6, 6, 7, 7, 8, 9],
        )
        p[:, 4] = pick(j + 3, [model.life_b] * 3 + [2, 3, 4, 5, 6])
        p[:, 5] = pick(j + 4, [model.trail] * 3 + [0, 1, 2, 3, 4, 5, 6])
        p[:, 6] = pick(j + 5, [model.lift] * 3 + [0, 10, 20, 25, 30, 40, 50, 60, 80])
        p[:, 7] = np.where(p[:, 6] == 0, 0, pick(j + 6, [1, 2, 2, 2, 3]))
        p[:, 8] = pick(j + 7, [1, 4, 5, 5, 6, 7] if var else [1, 1, 4, 4, 5, 5, 6, 7])
        p[:, 9] = pick(j + 8, [1, 2, 3, 3, 4, 5, 5, 6, 7])
        p[:, 10] = pick(j + 9, [1, 2, 3, 3, 4, 5, 5, 6, 7])
        p[:, 11] = pick(j + 10, [1, 1, 2, 3, 3, 4, 5, 6])
        p[:, 12] = pick(j + 11, [-100, -75, -50, -35, -25, -15, 0])
        p[:, 13] = pick(j + 12, [-50, -25, -10, 0, 0, 10, 20, 30, 45])
        p[:, 14] = pick(j + 13, [-40, -20, 0, 10, 15, 25, 40, 60, 80])
        p[:, 15] = pick(j + 14, [-75, -50, -25, -10, 0, 0, 10, 25])
        p[:, 16] = pick(j + 15, [0, 15, 25, 35, 50, 75, 90])
        p[:, 17] = pick(j + 16, [1, 2, 2, 3, 3, 4, 5])
        p[:, 18] = np.where(p[:, 8] == 1, 0, pick(j + 17, [1, 1, 2, 2, 3, 4]))
        p[:, 19] = pick(
            j + 18,
            [20, 25, 33, 40, 50, 50, 60, 67, 75, 80]
            if var
            else [25, 33, 50, 50, 67, 75, 100, 100, 100],
        )
        p[:, 20] = pick(
            j + 19,
            [20, 25, 33, 50, 67, 75, 100] if var else [0, 0, 33, 50, 75, 100, 100, 100],
        )
        p[:, 21] = pick(
            j + 20,
            [50, 60, 63, 70, 75, 80, 90, 100] if var else [63, 70, 75, 75, 80, 90, 100],
        )
        p[:, 22] = pick(j + 21, [0, 0, 1, 1, 1, 1, 2])
        p[:, 23] = pick(j + 22, [0, 1])
        p[:, 24] = pick(
            j + 23,
            [0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7]
            if var
            else [0, 0, 0, 0, 0, 0, 0, 4, 5, 6, 7],
        )
        p[:, 25] = pick(j + 24, [-30, -15, 0, 0, 0, 10, 25, 50, 75, 100])
        p[:, 27] = pick(j + 25, [0, 0, 0, 0, 0, 100, 150, 200, 250])
        p[:, 28] = pick(
            j + 26,
            [60, 75, 85, 100, 100, 100, 110, 125]
            if var
            else [85, 100, 100, 100, 100, 115],
        )
        # 优先旧报价样本，保留大量整组可比的自然对照。
        if group != "cash":
            orig = sample[:, j + 27] < 0.35
            p[orig, 1:3] = model[1:3]
            p[orig, 4:8] = model[4:8]
        if group in ("clock", "single"):
            fixed = change != i
            p[fixed, 8:] = model[8:]
            if group == "clock":
                p[fixed, 26] = 1 if ua else pick(j + 28, [2, 3])[fixed]
                if not ua:
                    p[fixed & (p[:, 26] == 3), 19] = 50
                p[fixed, 3] = pick(
                    j + 29, [4, 5, 5, 5, 6, 7] if ua else [5, 6, 7, 7, 7, 8]
                )[fixed]
        if group == "clock":
            p[change == i, 3] = pick(
                j + 30, [3, 4, 5, 5, 6, 7] if ua else [5, 6, 7, 7, 8, 9]
            )[change == i]
        out.append(p)
    return np.vstack(out), weights, np.column_stack((pos, pos + n, pos))


def pair(args, i):
    sides, alloc, jobs = args
    left_idx, k, w = jobs[i]
    return r.Plan(
        r.Rule(*map(int, sides[left_idx])),
        r.Rule(*map(int, sides[k])),
        r.Funds(*map(int, alloc[w])),
    )


def subset(args, sel):
    return args[0], args[1], np.ascontiguousarray(args[2][sel])


def filters(args, x, ok):
    a, w, ix = args
    left = a[ix[:, 0]]
    right = a[ix[:, 1]]
    normal = (left[:, 3] != 6) & (right[:, 3] != 6)
    stagger = normal & (left[:, 3] != right[:, 3])
    enough = (w[ix[:, 2], 1:3].min(axis=1) >= 25) & (w[ix[:, 2], 1:3].max(axis=1) <= 75)
    # 实际回应数用侧别。日报另按不重复日计，不把两侧买同股说成两次独立机会。
    cash = (x[:, 14] >= 3) & (x[:, 15] >= 2)
    moving = cash & (x[:, 16] >= 2)
    two = ((left[:, 8] > 0) & (left[:, 19] < 100)) | (
        (right[:, 8] > 0) & (right[:, 19] < 100)
    )
    clean = grid.okclean(x) & stagger & enough
    # t6 是触发，不用卖出年龄事后反推。
    new = (x[:, 10] < 0.50) & (x[:, 9] <= 0.30) & (x[:, 8] <= 0.13) & enough
    return {
        k: ok & v
        for k, v in dict(
            any=True,
            stagger=stagger,
            actual=cash,
            moving=moving,
            split=two & moving,
            movement=normal & moving,
            balanced=new,
            balanced_change=new & moving,
            balanced_part=new & moving & two,
            clean=clean,
            clean_cash=clean & cash,
            clean_change=clean & moving,
            clean_part=clean & moving & two,
            no_both=(left[:, 3] != 6) | (right[:, 3] != 6),
        ).items()
    }


def process(data, base, group, window):
    start, cut = grid.WINDOWS[window]
    x = grid.through(data, start, cut)
    lo = x.lo(start)
    n = len(x.days) - lo
    power = WIDE if window == "post" else WALK
    args = make(base, group, power)
    modes = grid.MODES if window != "past" else grid.PAST
    best, ok, raw, scenes, stats = grid.robust(x, start, args, base, modes, True)
    summary = []
    picks = []
    econ = []
    offers = []
    ctx = dict(window=window, base=base, group=group, power=power)
    ref = grid.calculate(x, lo, batch.encode(list(r.OLD.values())), "matched")
    hit = {k: grid.beat(best, u) for k, u in zip(r.OLD, ref, strict=True)}
    merit = grid.value(best, n)
    shocks = np.array(stats)
    gain_floor = shocks[:, :, 0].min(axis=0)
    dd_ceiling = shocks[:, :, 1].max(axis=0)

    def choice(idx):
        return dict(
            **ctx,
            idx=int(idx),
            raw=raw[idx],
            primary=merit[idx],
            floor=gain_floor[idx],
            worst_dd=dd_ceiling[idx],
            **dict(zip(e.FIELDS, best[idx], strict=True)),
            **{"vs_" + m: scores[idx] for m, scores in zip(modes, scenes, strict=True)},
        )

    for kind, m in filters(args, best, ok).items():
        if not m.any():
            continue
        summary.append(
            dict(
                **ctx,
                kind=kind,
                count=m.sum(),
                median=np.median(best[m, 0]),
                maximum=best[m, 0].max(),
                max_sharpe=best[m, 4].max(),
                min_dd=best[m, 1].min(),
                **{"beat_" + k: np.sum(m & v) for k, v in hit.items()},
            )
        )
        for how, v in (
            ("peak", raw),
            ("main", merit),
            ("gain", best[:, 0]),
            ("sharpe", best[:, 4]),
            ("protect", gain_floor),
            ("risk", best[:, 0] / (0.02 + best[:, 1])),
            ("stress", gain_floor / (0.05 + dd_ceiling)),
        ):
            idx = np.argmax(np.where(m, v, -np.inf))
            picks.append(dict(kind=kind, how=how, **choice(idx)))
        if window != "post" and m.sum() >= 3:
            top = np.flatnonzero(m)[np.argsort(-raw[m], kind="stable")[:3]]
            for rank, i in enumerate(top):
                econ.append(dict(kind=kind, rank=rank, **choice(i)))
        if window == "post" and kind in (
            "any",
            "clean",
            "moving",
            "clean_change",
            "balanced_change",
            "clean_part",
        ):
            for how, v in (
                ("score", raw),
                ("income", best[:, 0]),
                ("sharpe", best[:, 4]),
                ("stress", gain_floor / (0.05 + dd_ceiling)),
            ):
                top = np.flatnonzero(m)[np.argsort(-v[m], kind="stable")[:32]]
                for rank, i in enumerate(top):
                    offers.append(dict(kind=kind, rank=rank, how=how, **choice(i)))
    digest = sha256(
        np.round(np.column_stack([best, raw, scenes.T]), 10).astype("<f8").tobytes()
    ).hexdigest()
    return (
        picks,
        summary,
        econ,
        offers,
        [dict(**ctx, n=n, positions=1 << power, eligible=ok.sum(), digest=digest)],
    )


def run(data):
    check()
    parts = {"peaks": [], "summary": [], "three": [], "top": [], "size": []}
    t = monotonic()
    for base, group in product(grid.BASES, GROUPS):
        a = make(base, group, WALK)
        b = make(base, group, WIDE)
        for s, k in enumerate([1, 0]):
            np.testing.assert_array_equal(a[0][a[2][:, k]], b[0][b[2][: 1 << WALK, k]])
        np.testing.assert_array_equal(a[1], b[1][: 1 << WALK])
        del a, b
        for window in grid.WINDOWS:
            for key, rows in zip(
                parts, process(data, base, group, window), strict=True
            ):
                parts[key] += rows
            print(base, group, window, round(monotonic() - t, 1), flush=True)
    return {k: pd.DataFrame(v) for k, v in parts.items()}


def policies(tables):
    """跨四个分层组比较时严格按各自同一训练期的六场景分数。"""
    v = tables["three"]
    out = {}
    models = {}
    for base, group in product(grid.BASES, GROUPS):
        models[base, group] = make(base, group, WALK)
    for base in grid.BASES:
        for kind in (
            "any",
            "no_both",
            "stagger",
            "actual",
            "moving",
            "split",
            "movement",
        ):
            store = {}
            x = v[(v.base == base) & (v.kind == kind)]
            for window, start in grid.PERIOD.items():
                winners = (
                    x[x.window == window]
                    .sort_values("raw", ascending=False, kind="stable")
                    .head(3)
                )
                if len(winners) == 3:
                    store[start] = [
                        pair(models[base, p.group], int(p.idx))
                        for p in winners.itertuples()
                    ]
            if len(store) != 3:
                continue
            name = f"wide_{base}_{kind}"
            out[name + "_freeze"] = store[FIRST][0]
            for j in range(3):
                out[name + ("_walk" if j == 0 else f"_member{j}")] = {
                    k: x[j] for k, x in store.items()
                }
    return out
