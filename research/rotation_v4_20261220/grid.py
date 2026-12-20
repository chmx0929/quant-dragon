"""第一轮动态换股。分段诚实地重新评估，参数位置可重复，年度之间的持仓不强制清空。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd

from . import batch
from . import engine as e
from . import rules as r
from .inputs import FIRST, check

MODES = ("matched", "direct", "five", "joint", "late", "joint_late")
PAST = ("matched", "direct", "five", "directFive", "late", "directFive_late")
WINDOWS = {
    "past": (20170101, 20230101),
    "to24": (FIRST, 20250101),
    "to25": (FIRST, 20260101),
    "post": (FIRST, 0),
}
PERIOD = {"past": FIRST, "to24": 20250101, "to25": 20260101}
BASES = ("KK4", "GK4")
FUNDS = [
    r.Funds(),
    r.Funds(0, 35, 35),
    r.Funds(0, 65, 65),
    r.KK,
    r.GK,
    r.Funds(1, 35, 65),
    r.Funds(1, 65, 35),
]
LIVES = list(product(range(3, 10), repeat=2))
MID = [(4, 7), (5, 7), (6, 6), (7, 5), (7, 4)]
FACTORS = [
    (5, 5, 1),
    (1, 1, 2),
    (2, 2, 1),
    (3, 3, 3),
    (4, 4, 5),
    (5, 6, 2),
    (6, 7, 4),
    (7, 5, 6),
    (4, 5, 1),
    (5, 1, 1),
    (5, 3, 1),
    (5, 5, 4),
]
ACTIONS = [
    (0, 100, 0),
    (2, 100, 0),
    (2, 50, 0),
    (3, 100, 0),
    (8, 100, 100),
    (9, 100, 100),
    (10, 100, 100),
]
ACTIONS += [
    (k, shares, ratio)
    for k in (1, 4, 5, 6, 7)
    for shares, ratio in [(100, 0), (50, 0), (100, 100), (50, 50), (50, 100)]
]


def design(scope="full"):
    """一个配置配一组相邻寿命。保留固定、提前和仅延长对照，不在完全无用的维度重复展开。"""
    out = []
    for (style, share, par), f, h in product(ACTIONS, range(len(FACTORS)), range(3)):
        if style == 0 and (f or h):
            continue
        if style == 10 and f:
            continue
        if scope == "middle" and (f or h):
            continue
        out.append((style, share, par, f, h))
    return out


def pair(base, dims, lives, w):
    old = r.OLD[base]
    style, share, par, f, h = dims
    hold, q, m = FACTORS[f]

    def one(side, p, n):
        if h and h != side + 1:
            return p._replace(life=n)
        return p._replace(
            life=n,
            style=style,
            share=share,
            parallel=par,
            hold=hold,
            quality=q,
            market=m,
        )

    return r.Plan(one(0, old.left, lives[0]), one(1, old.right, lives[1]), w)


def axes(scope, base):
    return (
        (design(scope), LIVES, FUNDS)
        if scope == "full"
        else (design(scope), MID, [FUNDS[0], r.OLD[base].funds])
    )


def setup(base, scope):
    dims, lives, funds = axes(scope, base)
    grid = [pair(base, v, p, funds[0]) for v, p in product(dims, lives)]
    side, _, seeds = batch.encode(grid)
    choices = np.repeat(seeds, len(funds), axis=0)
    choices[:, 2] = np.tile(np.arange(len(funds)), len(seeds))
    return side, np.array(funds, np.int32), choices


def recover(base, scope, idx):
    dims, lives, funds = axes(scope, base)
    i, j, k = np.unravel_index(idx, (len(dims), len(lives), len(funds)))
    return pair(base, dims[i], lives[j], funds[k])


def value(x, n):
    return (
        np.log1p(x[:, 0]) * 242.0 / n
        + 0.8 * ((x[:, 2] * x[:, 3] + 5) / (x[:, 3] + 10) - 0.5)
        + 0.15 * x[:, 4]
        - 1.5 * x[:, 1]
    )


def calculate(data, lo, args, mode, ev=None):
    x = data.feed
    empty = np.empty((len(args[2]), 0))
    mask = e.faults(x.t) if ev is None else ev
    return batch.run(
        x.t, x[1:], *args, lo, len(data.days), *e.mode_arg(mode), mask, empty
    )


def okclean(x):
    return (
        (x[:, 0] > 0)
        & (x[:, 10] <= 0.2500000001)
        & (x[:, 11] <= 0.5000000001)
        & (x[:, 8] <= 0.1300000001)
        & (x[:, 9] <= 0.3000000001)
    )


def beat(a, base):
    return (
        (a[:, 0] >= base[0] - 1e-10)
        & (a[:, 1] <= base[1] + 1e-10)
        & (a[:, 2] >= base[2] - 1e-10)
        & (a[:, 4] >= base[4] - 1e-10)
    )


def robust(data, start, args, base, modes=MODES, details=False):
    lo = data.lo(start)
    n = len(data.days) - lo
    anchor = batch.encode([r.OLD[base]])
    scores = []
    ok = np.ones(len(args[2]), bool)
    scenes = []
    best = None
    for mode in modes:
        x = calculate(data, lo, args, mode)
        q = calculate(data, lo, anchor, mode)
        if best is None:
            best = x
        scores.append(value(x, n) - value(q, n)[0])
        ok &= x[:, 3] * 242 >= n * 8
        if details:
            scenes.append(x[:, [0, 1, 2, 4]])
    raw = (
        0.5 * np.mean(scores, axis=0)
        + 0.25 * np.minimum.reduce(scores)
        + 0.25 * scores[0]
    )
    return best, ok, raw, np.array(scores), scenes


def through(data, start, end):
    # 物理截短行情，训练末日持仓只按末收计价，无提前清仓或隐含可成交性字段。
    return data.trim(end) if end else data


def surface(raw, dims, lives, funds):
    v = raw.reshape(len(dims), len(lives), len(funds))
    dist = np.abs(np.array(lives)[:, None, :] - np.array(lives)[None, :, :]).sum(axis=2)
    w = dist == np.where(dist > 0, dist, np.inf).min(axis=1)[:, None]
    z = v.copy()
    low = v.copy()
    for j, m in enumerate(w):
        z[:, j] = 0.5 * (v[:, j] + v[:, m].mean(axis=1))
        low[:, j] = np.minimum(v[:, j], v[:, m].min(axis=1))
    return z.ravel(), low.ravel()


def groups(base, scope, best, ok):
    dims, lives, funds = axes(scope, base)
    n = len(funds)
    params = np.repeat(np.array(dims), len(lives) * n, axis=0)
    style, share, par, f, h = params.T
    terms = np.tile(np.repeat(np.array(lives), n, axis=0), (len(dims), 1))
    timing = (terms[:, 0] != terms[:, 1]) & ~(terms == 6).any(axis=1)
    clean = timing & okclean(best)
    full = (style >= 4) & (style <= 7)
    part = full & (share < 100) & (par > 0)
    swap = full & (par > 0) & (best[:, 14] >= 3)
    holder = full & (par == 0)
    return dict(
        any=ok,
        serial=ok & holder,
        cash=ok & swap,
        part=ok & part,
        all=ok & full,
        stagger=ok & timing,
        stag_serial=ok & timing & holder,
        stag_cash=ok & timing & swap,
        stag_part=ok & timing & part,
        none6=ok & ~(terms == 6).any(axis=1),
        clean=ok & clean,
        clean_cash=ok & clean & swap,
        clean_part=ok & clean & part,
        clean_serial=ok & clean & holder,
        clean_dual=ok & clean & full & (h == 0),
        clean_one=ok & clean & full & (h != 0),
        both6=ok & (terms == 6).all(axis=1),
        extend=ok & (style == 3),
        early=ok & (style == 1),
        extra=ok & (style == 8),
        due=ok & (style == 9),
        only_weak=ok & (style == 2),
        fixed=ok & (style == 0),
    )


def process(data, window, base, scope):
    start, end = WINDOWS[window]
    data = through(data, start, end)
    n = len(data.days) - data.lo(start)
    args = setup(base, scope)
    dims, lives, funds = axes(scope, base)
    ref = calculate(data, data.lo(start), batch.encode(list(r.OLD.values())), "matched")
    modes = PAST if window == "past" else MODES
    best, ok, raw, scores, _ = robust(data, start, args, base, modes)
    smooth, minimum = surface(raw, dims, lives, funds)
    rows = []
    summary = []
    central = []
    beaten = {k: beat(best, y) for k, y in zip(r.OLD, ref, strict=True)}
    masks = groups(base, scope, best, ok)
    context = dict(window=window, base=base, scope=scope)

    def choice(i):
        d, j, k = np.unravel_index(i, (len(dims), len(lives), len(funds)))
        return dict(
            **context,
            idx=i,
            **dict(
                zip("style share parallel profile side".split(), dims[d], strict=True)
            ),
            a=lives[j][0],
            b=lives[j][1],
            weight=k,
            smoothed=smooth[i],
            low=minimum[i],
            raw=raw[i],
            **dict(zip(e.FIELDS, best[i], strict=True)),
            **{"vs_" + m: u[i] for m, u in zip(modes, scores, strict=True)},
        )

    if scope == "middle":
        for i in range(len(best)):
            central.append(dict(**choice(i), valid=ok[i]))
    if not ok.any():
        raise ValueError(f"无满足交易数的参数 {context}")
    for name, mask in masks.items():
        if not np.any(mask):
            continue
        summary.append(
            dict(
                **context,
                kind=name,
                count=mask.sum(),
                total=len(ok),
                days=n,
                eligibility=ok.sum(),
                maximum=best[mask, 0].max(),
                median=np.median(best[mask, 0]),
                max_sharpe=best[mask, 4].max(),
                min_dd=best[mask, 1].min(),
                **{"beat_" + k: np.sum(mask & v) for k, v in beaten.items()},
            )
        )
        for metric, v in [
            ("middle", smooth),
            ("guarantee", minimum),
            ("peak", raw),
            ("gain", best[:, 0]),
            ("sharpe", best[:, 4]),
            ("lowdd", -best[:, 1]),
        ]:
            i = np.argmax(np.where(mask, v, -np.inf))
            rows.append(dict(kind=name, how=metric, **choice(i)))
    check = sha256(
        np.round(np.column_stack([best, raw, smooth, minimum, scores.T]), 10)
        .astype("<f8")
        .tobytes()
    ).hexdigest()
    meta = dict(
        **context,
        days=n,
        sides=len(args[0]),
        positions=len(raw),
        ok=ok.sum(),
        digest=check,
    )
    return rows, summary, central, [meta]


def run(data, scope="full"):
    check()
    frames = {"peaks": [], "summary": [], "central": [], "size": []}
    then = monotonic()
    for base, window in product(BASES, WINDOWS):
        tables = process(data, window, base, scope)
        for key, values in zip(frames, tables, strict=True):
            frames[key] += values
        print(
            scope,
            base,
            window,
            len(tables[0]),
            tables[-1][0]["positions"],
            round(monotonic() - then, 1),
            flush=True,
        )
    return {k: pd.DataFrame(v) for k, v in frames.items() if v}


def policies(tables, scope="full"):
    """只依赖各训练窗口的固定参数簇，顺序版本不能从全段结果倒选。"""
    out = {}
    for base in BASES:
        for kind in (
            "any",
            "serial",
            "cash",
            "part",
            "stag_serial",
            "stag_cash",
            "stag_part",
            "all",
        ):
            s = tables["peaks"]
            a = s[(s.base == base) & (s.kind == kind) & (s.how == "middle")].set_index(
                "window"
            )
            chosen = {}
            for period, start in PERIOD.items():
                if period not in a.index:
                    break
                chosen[start] = recover(base, scope, int(a.at[period, "idx"]))
            if len(chosen) != len(PERIOD):
                continue
            key = f"{scope}_{base}_{kind}"
            out[key + "_freeze"] = chosen[FIRST]
            out[key + "_walk"] = chosen
    return out
