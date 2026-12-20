"""用同一组突破参数跨两族和四种领涨退出背景验证。报价由信号日晚确定。"""

from __future__ import annotations

from itertools import product
from time import monotonic

import numpy as np
import pandas as pd

from research.multi_v4_20261220.timing import short

from . import bridge, fast, grid, simple
from . import design as d
from . import engine as e

PIN = "8b184fc390b0f07aad869ef0358a6b7422372669cfaaca88b0403a45f8700b34"
SHAPE = (6, 4, 4)
PARAMS = tuple(product(range(0, 60, 10), range(2, 6), range(1, 5)))
FIXED = PARAMS.index((30, 4, 2))
BACKS = ("fast", "reduced", "slope", "stages")
LABELS = (*d.METHODS, "late_break", "late_joint")
WEIGHTS = tuple((50, -shift) for shift in simple.LEVELS)


def breakout(r, k):
    if k < 0:
        return r
    bp, n, trail = PARAMS[k]
    return r._replace(breakout=bp, life_b=n, trail_b=trail)


def arms(key, back):
    method = (
        "base" if back == "fast" else ("atr50" if back == "reduced" else "driftAtr")
    )
    p = bridge.fixed(key, method, 6 if back in ("fast", "reduced") else 7, 2, 0)
    slow, quick = (p.left, p.right) if key == "KK" else (p.right, p.left)
    if back == "stages":
        quick = quick._replace(first=50, day1=2, life=4, time_lift=1)
    return slow, quick


def pair(key, left, right, delta):
    if key == "KK":
        return d.Pair(left, right, 50, -delta)
    return d.Pair(right, left, 50, delta)


def scenes(t, lo, tr, strict):
    yield from grid.scopes(t, lo, tr, "reg" if strict else "early")
    ev = e.blank(t)
    ev[:, 2] = 5
    yield "late_break", "matched", ev
    if strict:
        yield "late_joint", "joint_late", e.blank(t)
    else:
        ev = e.blank(t)
        ev[:, 2] = 3
        yield "late_joint", "directFive", ev


def smooth(a, common):
    shape = SHAPE if common else SHAPE * 2
    b = (a.diagonal().copy() if common else a).reshape(shape)
    s = b.copy()
    n = np.ones_like(s)
    for axis in range(len(shape)):
        for step in (-1, 1):
            v = np.roll(b, step, axis)
            place = [slice(None)] * len(shape)
            place[axis] = 0 if step == 1 else -1
            v[tuple(place)] = 0.0
            s += v
            n += 1.0
            n[tuple(place)] -= 1.0
    return (s / n).reshape((-1,) if common else a.shape)


def build():
    book = {}
    keys = {}
    for key, back in product(d.FAMILY, BACKS):
        keys[key, back] = [
            np.array(
                [book.setdefault(breakout(v, i), len(book)) for i in range(len(PARAMS))]
            )
            for v in arms(key, back)
        ]
    return np.array(list(book), float), keys


def evaluate(t, lo, strict, check=True):
    tr = d.atr(t)
    book, keys = build()
    # 同样的慢侧预算在联动前只需重放一次，但每个两仓和配比仍按现金独立合账。
    shape = (len(LABELS), len(keys), len(PARAMS), len(PARAMS), len(WEIGHTS))
    delta = np.zeros(shape)
    min_n = np.full(shape[2:4], np.inf)
    sizes = []
    sanity = []
    for k, (label, mode, ev) in enumerate(scenes(t, lo, tr, strict)):
        assert label == LABELS[k]
        batch = fast.batch(t, book, lo, mode, ev, tr, WEIGHTS)
        originals = {key: grid.reference(t, lo, key, mode, ev, tr) for key in d.FAMILY}
        for j, ((key, back), (slow, quick)) in enumerate(keys.items()):
            val = fast.grid(batch, slow, quick)
            delta[k, j] = val[:, :, :, 0] - originals[key][0]
            min_n = np.minimum(min_n, val[:, :, :, 4].min(axis=-1))
            if check:
                # 同时核验首尾格点、统一 30 基点与异侧参数。G/K 时慢侧在右。
                a, b, c = ((0, len(PARAMS) - 1, 0), (FIXED, FIXED, 1), (84, 21, 2))[
                    j % 3
                ]
                arm_s, arm_q = arms(key, back)
                policy = pair(
                    key, breakout(arm_s, a), breakout(arm_q, b), simple.LEVELS[c]
                )
                ref = grid.reference(t, lo, key, mode, ev, tr, policy)
                err = np.abs(ref - val[a, b, c]).max()
                assert err < 1.0e-8, (key, back, label, err)
                sanity.append(
                    dict(
                        family=key,
                        back=back,
                        mode=label,
                        origin=mode,
                        slow=a,
                        quick=b,
                        shift=simple.LEVELS[c],
                        error=err,
                    )
                )
        sizes.append(
            dict(
                test=label,
                origin=mode,
                sides=len(book),
                paths=len(batch.raw),
                pairs=len(keys) * len(PARAMS) ** 2 * len(WEIGHTS),
            )
        )
    mean = delta.mean(axis=(0, 1, 4))
    worst = delta.mean(axis=0).min(axis=(0, 3))
    stress = delta.mean(axis=(1, 4)).min(axis=0)
    eligible = min_n * 242 >= (len(t.day) - lo) * 8
    raw = 0.6 * mean + 0.2 * worst + 0.2 * stress
    return (
        raw,
        eligible,
        sizes,
        sanity,
        (mean, worst, stress, min_n, delta.mean(axis=(1, 4))),
    )


def select(t, name, first, end):
    hi = t.day.searchsorted(end or 20990101)
    lo = t.day.searchsorted(first)
    t = short(t, hi)
    raw, ok, sizes, proof, info = evaluate(t, lo, first != 20170101)
    mean, worst, stress, min_n, parts = info
    order = np.arange(len(PARAMS))
    choice = []
    rank = []
    for common in (False, True):
        label = "unified" if common else "separate"
        i, j = (order, order) if common else tuple(np.indices(raw.shape).reshape(2, -1))
        v = smooth(raw, common).ravel()
        eligible = ok[i, j]
        for metric, z in (("peak", raw[i, j]), ("smooth", v)):
            k = int(np.where(eligible, z, -np.inf).argmax())
            a, b = (int(i[k]), int(j[k])) if eligible[k] else (-1, -1)
            choice.append(
                dict(
                    window=name,
                    kind=label,
                    metric=metric,
                    slow=a,
                    quick=b,
                    eligible=int(eligible.sum()),
                    start=t.day[lo],
                    stop=t.day[-1],
                    raw=raw[a, b] if a >= 0 else np.nan,
                    smooth=v[k] if a >= 0 else np.nan,
                )
            )
        sub = pd.DataFrame(
            dict(
                window=name,
                kind=label,
                slow=i,
                quick=j,
                mean=mean[i, j],
                weak=worst[i, j],
                stress=stress[i, j],
                min_n=min_n[i, j],
                ok=eligible,
                raw=raw[i, j],
                smooth=v,
            )
        )
        if name == "reg":
            for k, c in enumerate(LABELS):
                sub[c] = parts[k, i, j]
        rank.append(sub)
    return (
        choice,
        pd.concat(rank, ignore_index=True),
        [{**v, "window": name} for v in sizes],
        [{**v, "window": name} for v in proof],
    )


def run(env):
    d.verify("BALANCE_PLAN.md", PIN)
    start = monotonic()
    picks, bank, volume, tests = [], [], [], []
    for window, (lo, end) in simple.bounds()[0].items():
        rows, frame, sizes, cross = select(env.t, window, lo, end)
        picks.extend(rows)
        bank.append(frame)
        volume.extend(sizes)
        tests.extend(cross)
        print("突破筛选", window, round(monotonic() - start, 1), flush=True)
    return dict(
        prices=pd.DataFrame(
            PARAMS, columns=["breakout", "life_b", "trail_b"]
        ).reset_index(),
        chosen=pd.DataFrame(picks),
        surface=pd.concat(bank, ignore_index=True),
        volume=pd.DataFrame(volume),
        cross=pd.DataFrame(tests),
    ), {"surface", "cross"}
