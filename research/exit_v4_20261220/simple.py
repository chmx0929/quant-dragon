"""固定报价的少参数备选、分层顺序选择和逐笔拒单。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd

from research.multi_v4_20261220.timing import short

from . import compact as co
from . import design as d
from . import engine as e
from . import grid

PIN = "a3dea3dccfe90252b8d5c6e2f50704b3fd752169ac7509dd929a20bc554f99cd"
SCORE = "9918715564d046860571f10b50eb4f115d9bbcfe9692d889ba55e33bd3763922"
METHODS = {
    "base": {},
    "half": dict(first=50, day1=2, time_lift=1),
    "third": dict(first=33, day1=2, time_lift=1),
    "early": dict(first=67, day1=2, time_lift=1),
    "profit": dict(first=50, win1=5),
    "atr": dict(first=50, win1=1, loss1=1, scaled=1, stop=2),
    "trail": dict(pull=4, lock=8, stop=6),
    "drift": dict(clock=2, start=4, lookback=3, clock_lift=1),
    "driftHalf": dict(
        clock=2, start=4, lookback=3, clock_lift=1, first=50, day1=2, time_lift=1
    ),
}
LEVELS = (0, 15, 25)
BINS = ("any", "one", "away", "both", "fixed", "split", "solo")
META = tuple(product(METHODS, (5, 6, 7)))
FOLDS = ("staged", "w3", "w5", "grow")
SCOPES = (*d.METHODS, "pause", "family", "own")


def choices(key):
    s = d.baseline(key)
    sign = -1 if key == "KK" else 1

    def options(p):
        return [p._replace(life=term, **METHODS[k]) for k, term in META]

    return [
        d.Pair(a, b, 50, w * sign)
        for a, b, w in product(options(s.left), options(s.right), LEVELS)
    ]


def bounds():
    jobs = dict(d.DATES)
    clocks = {"staged": d.b.EFFECTIVE}
    for name in FOLDS[1:]:
        schedule = {}
        for y in range(2023, 2027):
            a = y - int(name[1:]) if name != "grow" else 2017
            key = f"y{a}_{y - 1}"
            if y == 2023 and a == 2017:
                key = "early"
            schedule[key] = d.b.G if y == 2023 else y * 10000 + 101
            jobs[key] = (a * 10000 + 101, y * 10000 + 101)
        clocks[name] = schedule
    return jobs, clocks


def remove(t, lo, job, tr, indices):
    n = len(indices)
    out = []
    for start in range(0, n, 256):
        ids = indices[start : start + 256]
        x = np.zeros((len(ids), len(t.day), 4), np.int32)
        i, j = np.where(ids >= 0)
        x[i, lo + ids[i, j], 0] = -1
        out.append(
            co.evaluate(
                t, lo, (job[0], job[1][start : start + 256], job[2]), tr, event=x
            )[0]
        )
    return np.vstack(out)


def scenarios(t, lo, plans, strict):
    tr = d.atr(t)
    job = co.packs(t, plans)
    scores = []
    ix = plans.index(d.baseline("KK" if plans[0].left.arm == 0 else "GK"))
    ids = None
    for label, mode, ev in grid.scopes(t, lo, tr, "reg" if strict else "early"):
        m, best = co.evaluate(t, lo, job, tr, mode, ev)
        if label == "matched":
            ids = best
        scores.append(m)
    lag = e.blank(t)
    lag[:, 3] = 106
    scores.append(co.evaluate(t, lo, job, tr, event=lag)[0])
    miss = e.blank(t)
    miss[lo + ids[ix][ids[ix] >= 0], 0] = -1
    scores.append(co.evaluate(t, lo, job, tr, event=miss)[0])
    scores.append(remove(t, lo, job, tr, ids))
    z = np.array(scores)
    np.testing.assert_allclose(z[-1, ix], z[-2, ix], rtol=1.0e-10, atol=1.0e-10)
    rel = z[:, :, 0] - z[:, ix : ix + 1, 0]
    raw = 0.5 * rel.mean(axis=0) + 0.3 * rel.min(axis=0) + 0.2 * rel[0]
    raw += 0.5 * np.clip(z[0, :, 8] - z[0, ix, 8], -0.3, 0.3) - 0.75 * (
        z[0, :, 10] - z[0, ix, 10]
    )
    eligible = z[:, :, 4].min(axis=0) * 242 >= (len(t.day) - lo) * 8
    return z, raw, eligible, ids, ix


def evaluate(t, lo, plans, strict):
    z, raw, eligible, ids, ix = scenarios(t, lo, plans, strict)
    arr = raw.reshape((len(META), len(META), len(LEVELS)))
    smooth = np.empty_like(arr)
    for i, j, k in np.ndindex(arr.shape):
        choices = [arr[i, j, k]]
        for delta in (-1, 1):
            if 0 <= i % 3 + delta < 3:
                choices.append(arr[i + delta, j, k])
            if 0 <= j % 3 + delta < 3:
                choices.append(arr[i, j + delta, k])
            if 0 <= k + delta < len(LEVELS):
                choices.append(arr[i, j, k + delta])
        smooth[i, j, k] = np.mean(choices)
    return z, raw, smooth.ravel(), eligible, ids, ix


def groups(plans):
    same = np.array([p.left.life == p.right.life for p in plans])
    six = np.array([int(p.left.life == 6) + int(p.right.life == 6) for p in plans])
    parts = np.array([int(p.left.first > 0) + int(p.right.first > 0) for p in plans])
    return dict(
        any=np.ones(len(same), bool),
        one=six == 1,
        away=(six == 0) & ~same,
        both=(parts == 2) & ~same,
        fixed=(parts == 0) & ~same,
        split=(parts >= 1) & ~same,
        solo=(parts == 1) & ~same,
    )


def select(t, key, window, left, right):
    z = short(t, t.day.searchsorted(right), physical=True) if right else t
    lo = z.day.searchsorted(left)
    plans = choices(key)
    strict = left >= 20180101
    y, raw, s, valid, dates, ref = evaluate(z, lo, plans, strict)
    out = []
    meta = dict(
        family=key,
        window=window,
        first=z.day[lo],
        last=z.day[-1],
        actual="joint" if strict else "directFive",
    )
    for kind, mask in groups(plans).items():
        ok = valid & mask
        for metric, v in [("smooth", s), ("raw", raw)]:
            j = np.where(ok, v, -np.inf).argmax() if ok.any() else ref
            p = plans[j]
            row = dict(
                **meta,
                idx=j,
                kind=kind,
                metric=metric,
                valid=int(ok.sum()),
                fallback=int(not ok.any()),
                smooth=s[j],
                raw=raw[j],
                model_a=META[j // 3 // len(META)][0],
                model_b=META[j // 3 % len(META)][0],
                la=p.left.life,
                lb=p.right.life,
                shift=p.shift,
                **dict(zip(co.FIELDS, y[0, j], strict=True)),
            )
            row.update(
                {
                    k + "_diff": value
                    for k, value in zip(SCOPES, y[:, j, 0] - y[:, ref, 0], strict=True)
                }
            )
            row.update(
                {
                    f"top{pos + 1}_day": z.day[lo + i] if i >= 0 else 0
                    for pos, i in enumerate(dates[j])
                }
            )
            out.append(row)
    frame = pd.DataFrame(y[0], columns=co.FIELDS)
    frame = frame.assign(
        idx=np.arange(len(plans)), raw=raw, smooth=s, eligible=valid, **meta
    )
    for i, k in enumerate(SCOPES):
        frame[k + "_score"] = y[i, :, 0]
    return (
        out,
        frame,
        dict(
            **meta,
            positions=len(y[0]),
            qualified=int(valid.sum()),
            hash=sha256(np.rint(y * 1.0e8).astype("<i8")).hexdigest(),
        ),
    )


def fixed():
    out = {}
    for key in d.FAMILY:
        sign = -1 if key == "KK" else 1
        for tag, a, b in (
            ("retain", 6, 5) if key == "KK" else ("retain", 5, 6),
            ("away", 5, 7),
            ("later", 7, 5),
            ("equal6", 6, 6),
        ):
            p = d.baseline(key, a, b)
            for method in ("base", "half", "third", "profit", "atr", "driftHalf"):
                for size in (0, 25):
                    out[f"S_{key}_{tag}_{method}_{size}"] = d.Pair(
                        p.left._replace(**METHODS[method]),
                        p.right._replace(**METHODS[method]),
                        50,
                        sign * size,
                    )
    return out


def policies(rows):
    rules = fixed()
    book = rows[rows.metric == "smooth"].set_index(["family", "window", "kind"])
    _, clocks = bounds()
    for key in d.FAMILY:
        plans = choices(key)
        for category in BINS:
            for method, dates in clocks.items():
                rules[f"R_{key}_{category}_{method}"] = {
                    day: plans[int(book.at[(key, part, category), "idx"])]
                    for part, day in dates.items()
                }
            for period in ("early", "long", "reg", "recent"):
                rules[f"L_{key}_{category}_{period}"] = plans[
                    int(book.at[(key, period, category), "idx"])
                ]
    return rules


def run(t):
    d.verify("SIMPLE_PLAN.md", PIN)
    d.verify("SIMPLE_SCORE.md", SCORE)
    started = monotonic()
    rows = []
    data = []
    log = []
    jobs, clocks = bounds()
    for window, (left, right) in jobs.items():
        for key in d.FAMILY:
            out, frame, c = select(t, key, window, left, right)
            rows.extend(out)
            data.append(frame)
            log.append(c)
        print(window, round(monotonic() - started, 1), "s", flush=True)
    picked = pd.DataFrame(rows)
    regs = policies(picked)
    rules = pd.DataFrame([row for tag, p in regs.items() for row in d.encode(p, tag)])
    book = pd.DataFrame(
        [
            dict(family=k, idx=i, **m)
            for k in d.FAMILY
            for i, p in enumerate(choices(k))
            for m in d.encode(p, "simple")
        ]
    )
    schedule = pd.DataFrame(
        [
            dict(method=kind, train=k, effective=v)
            for kind, val in clocks.items()
            for k, v in val.items()
        ]
    )
    return dict(
        small=picked,
        schedule=schedule,
        inventory=book,
        results=pd.concat(data),
        proof=pd.DataFrame(log),
        policy=rules,
    ), {"results", "inventory"}
