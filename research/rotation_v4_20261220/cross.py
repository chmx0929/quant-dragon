"""同一账户的两侧可以独立选择机制，不固定谁负责延长、谁负责腾出现金。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd

from . import batch, grid
from . import engine as e
from . import rules as r
from .inputs import FIRST, check


def types():
    # 固定和上一轮退出允许采用新的到期天数，转弱或波动触发窗口保持不变。
    out = dict(
        fixed={},
        atr=dict(fallback=1),
        drift=dict(fallback=2),
        parts=dict(fallback=3, share=50),
        strong=dict(style=3, extra=2),
        strength=dict(style=3, extra=1, strong=50, hold=4, market=5),
        weak=dict(style=2),
        reduce=dict(style=2, share=50, weak=-50),
        replace=dict(style=1),
        half=dict(style=1, share=50, improve=1),
        full=dict(style=1, parallel=100),
        fullhalf=dict(style=1, parallel=50, share=50),
        serial=dict(style=5),
        both=dict(style=5, parallel=100),
        part=dict(style=5, share=50, parallel=50),
        spread=dict(style=6, share=50, parallel=50),
        regime=dict(style=7, share=50, parallel=100),
        wait=dict(style=9, parallel=100),
        add=dict(style=8, parallel=100),
        alt=dict(
            style=4,
            parallel=100,
            weak=-50,
            edge=25,
            hold=4,
            quality=1,
            market=5,
            extra=1,
            strong=50,
        ),
        mild=dict(
            style=5,
            share=50,
            parallel=50,
            hurdle=-20,
            edge=5,
            start=3,
            market=5,
            improve=1,
        ),
        strict=dict(
            style=5,
            parallel=50,
            hurdle=15,
            edge=35,
            start=3,
            weak=-50,
            strong=50,
            extra=1,
            improve=1,
        ),
    )
    # 按持仓回落与新股交易性比较，避免把波动很高直接视为很强。
    for k in (1, 4, 5, 7):
        for portion in (50, 100):
            out[f"gap{k}_{portion}"] = dict(
                style=k, parallel=100, hold=3, quality=3, market=3, share=portion
            )
    return out


TERMS = range(3, 10)
TYPES = types()
LABELS = list(TYPES)
PER = len(TERMS) * len(TYPES)
COUNT = PER**2 * len(grid.FUNDS)


def bank(arm):
    return [
        r.side(arm, n, **dict(dict(style=0), **opts)).checked()
        for opts, n in product(TYPES.values(), TERMS)
    ]


def setup(base):
    orig = r.OLD[base]
    sides = bank(orig.left.arm) + bank(orig.right.arm)
    weights = np.array(grid.FUNDS, np.int32)
    ix = np.indices((PER, PER, len(weights)), dtype=np.int32).reshape(3, -1).T.copy()
    ix[:, 1] += PER
    return np.array(sides, np.int32), weights, ix


def recover(base, idx):
    a, b, k = np.unravel_index(int(idx), (PER, PER, len(grid.FUNDS)))
    orig = r.OLD[base]
    return r.Plan(bank(orig.left.arm)[a], bank(orig.right.arm)[b], grid.FUNDS[k])


def neighborhood(raw):
    # 同一机制一侧改变一天。寿命到界时不越入另一种规则。
    x = raw.reshape(len(TYPES), len(TERMS), len(TYPES), len(TERMS), -1)
    total = np.zeros_like(x)
    n = np.zeros_like(x)
    bottom = x.copy()
    for ax in (1, 3):
        for delta in (-1, 1):
            y = np.roll(x, delta, axis=ax)
            keep = np.ones(len(TERMS))
            keep[0 if delta == 1 else -1] = 0.0
            w = keep.reshape(tuple(len(TERMS) if k == ax else 1 for k in range(5)))
            total += y * w
            n += w
            bottom = np.minimum(bottom, np.where(w > 0, y, x))
    return (0.5 * (x + total / n)).ravel(), bottom.ravel()


def masks(args, best, ok):
    sides, w, index = args
    a = sides[index[:, 0]]
    b = sides[index[:, 1]]
    changed = (a[:, 8] > 0) | (b[:, 8] > 0)
    joint = (a[:, 8] > 0) & (b[:, 8] > 0)
    different = (a[:, 3] != b[:, 3]) & (a[:, 3] != 6) & (b[:, 3] != 6)
    full = ((a[:, 8] >= 4) & (a[:, 8] <= 7)) | ((b[:, 8] >= 4) & (b[:, 8] <= 7))
    part = (a[:, 19] < 100) | (b[:, 19] < 100)
    timed = (a[:, 20] == 0) & (b[:, 20] == 0)
    dynamic = (a[:, 8] == 1) | (b[:, 8] == 1) | full
    cash = dynamic & (best[:, 14] >= 3) & (best[:, 15] >= 1)
    switch = cash & (best[:, 16] >= 1)
    clean = grid.okclean(best) & different
    return {
        k: v & ok
        for k, v in dict(
            any=True,
            static=~changed,
            different=different,
            serial=timed & dynamic,
            cash=cash,
            switch=switch,
            part=switch & part,
            dual=switch & joint,
            adaptive=full,
            stag_serial=timed & dynamic & different,
            stag_switch=switch & different,
            stag_cash=cash & different,
            stag_part=switch & part & different,
            clean=clean,
            clean_serial=clean & timed & dynamic,
            clean_cash=clean & cash,
            clean_part=clean & part & switch,
            clean_switch=clean & switch,
            clean_dual=clean & joint & cash,
        ).items()
    }


def process(data, base, window):
    start, end = grid.WINDOWS[window]
    modes = grid.PAST if window == "past" else grid.MODES
    data = grid.through(data, start, end)
    args = setup(base)
    n = len(data.days) - data.lo(start)
    best, ok, raw, scenes, _ = grid.robust(data, start, args, base, modes)
    p, low = neighborhood(raw)
    refs = grid.calculate(
        data, data.lo(start), batch.encode(list(r.OLD.values())), "matched"
    )
    winners = {k: grid.beat(best, m) for k, m in zip(r.OLD, refs, strict=True)}
    info = dict(base=base, window=window)
    summary = []
    picks = []
    effects = []
    for kind, valid in masks(args, best, ok).items():
        if not valid.any():
            continue
        summary.append(
            dict(
                **info,
                kind=kind,
                count=valid.sum(),
                maximum=best[valid, 0].max(),
                median=np.median(best[valid, 0]),
                max_sharpe=best[valid, 4].max(),
                min_dd=best[valid, 1].min(),
                **{"beat_" + k: (v & valid).sum() for k, v in winners.items()},
            )
        )
        for how, criterion in [
            ("middle", p),
            ("peak", raw),
            ("low", low),
            ("gain", best[:, 0]),
            ("sharpe", best[:, 4]),
            ("dd", -best[:, 1]),
        ]:
            idx = np.argmax(np.where(valid, criterion, -np.inf))
            i, j, k = np.unravel_index(idx, (PER, PER, len(grid.FUNDS)))
            picks.append(
                dict(
                    **info,
                    kind=kind,
                    how=how,
                    idx=idx,
                    first=LABELS[i // len(TERMS)],
                    second=LABELS[j // len(TERMS)],
                    a=TERMS[i % len(TERMS)],
                    b=TERMS[j % len(TERMS)],
                    weight=k,
                    smoothed=p[idx],
                    low=low[idx],
                    raw=raw[idx],
                    **dict(zip(e.FIELDS, best[idx], strict=True)),
                    **{"vs_" + m: u[idx] for m, u in zip(modes, scenes, strict=True)},
                )
            )
    # 固定交易价、持有期、对侧规则、本金分配，只切换一侧。重复路径保留，不把样本数当独立。
    xx = best.reshape(
        len(TYPES), len(TERMS), len(TYPES), len(TERMS), len(grid.FUNDS), -1
    )
    for j, cube in enumerate((xx, xx.transpose(2, 3, 0, 1, 4, 5))):
        for k, label in enumerate(TYPES):
            if k == 0:
                continue
            diff = (cube[k] - cube[0]).reshape(-1, e.NSTAT)
            effects.append(
                dict(
                    **info,
                    side=j,
                    label=label,
                    n=len(diff),
                    changed=(np.abs(diff[:, 0]) > 1e-9).sum(),
                    return_up=(diff[:, 0] > 1e-9).sum(),
                    dd_down=(diff[:, 1] < -1e-9).sum(),
                    win_up=(diff[:, 2] > 1e-9).sum(),
                    sharpe_up=(diff[:, 4] > 1e-9).sum(),
                    ret=np.median(diff[:, 0]),
                    sharpe=np.median(diff[:, 4]),
                    risk=np.median(diff[:, 1]),
                    average=np.mean(diff[:, 0]),
                )
            )
    digest = sha256(
        np.round(np.column_stack([best, raw, p, low, scenes.T]), 10)
        .astype("<f8")
        .tobytes()
    ).hexdigest()
    return (
        picks,
        summary,
        effects,
        [dict(**info, n=n, positions=COUNT, eligible=ok.sum(), digest=digest)],
    )


def run(data):
    check()
    out = {"peaks": [], "summary": [], "effects": [], "size": []}
    start = monotonic()
    for base, window in product(grid.BASES, grid.WINDOWS):
        for key, table in zip(out, process(data, base, window), strict=True):
            out[key] += table
        print(base, window, COUNT, round(monotonic() - start, 1), flush=True)
    return {k: pd.DataFrame(v) for k, v in out.items()}


def policies(tbl):
    out = {}
    for base, kind in product(
        grid.BASES,
        (
            "any",
            "serial",
            "cash",
            "switch",
            "part",
            "dual",
            "adaptive",
            "stag_serial",
            "stag_cash",
            "stag_switch",
            "stag_part",
        ),
    ):
        df = tbl["peaks"]
        a = df[(df.base == base) & (df.kind == kind) & (df.how == "middle")].set_index(
            "window"
        )
        plans = {
            dt: recover(base, int(a.at[k, "idx"]))
            for k, dt in grid.PERIOD.items()
            if k in a.index
        }
        if len(plans) == 3:
            stem = f"cross_{base}_{kind}"
            out[stem + "_freeze"] = plans[FIRST]
            out[stem + "_walk"] = plans
    return out
