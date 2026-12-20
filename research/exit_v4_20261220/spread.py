"""针对单个触发日集中度重选期限、止盈、止损及减仓。所有候选由同一公式构造。"""

from __future__ import annotations

from itertools import product
from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from research.duo_v4_20261220 import portfolio as po
from research.multi_v4_20261220.timing import short

from . import (
    balance as b,
)
from . import (
    bridge,
    simple,
    suite,
)
from . import (
    compact as co,
)
from . import design as d
from . import (
    engine as e,
)

PIN = "61a4ae9c3364b774046f361a1b1733136b2f23d8513732c164f4b626983f8f36"
FAST = {
    "all2": dict(life=2),
    "all3": dict(life=3),
    "all4": dict(life=4),
    **{
        f"half{i}{j}": dict(life=j, first=50, day1=i, time_lift=1)
        for i, j in ((1, 3), (2, 3), (2, 4), (2, 5), (3, 5))
    },
    "steps124": dict(life=4, first=33, day1=1, second=34, day2=2, time_lift=1),
    "steps235": dict(life=5, first=33, day1=2, second=34, day2=3, time_lift=1),
    "wave4": dict(life=4, **bridge.VARIANTS["atr50"]),
    "red24": dict(life=4, first=50, day1=2, time_lift=1, state=2),
}
SLOW = {
    **{k: bridge.VARIANTS[k] for k in ("base", "atr33", "atr50", "drift", "driftAtr")},
    "drift33": dict(**bridge.VARIANTS["atr33"], **bridge.VARIANTS["drift"]),
    "steps": dict(first=33, day1=3, second=34, day2=5, time_lift=1),
    "mixed": dict(**bridge.VARIANTS["atr33"], second=34, day2=5, time_lift=1),
    "stair": dict(first=33, win1=1, loss1=1, second=34, win2=2, stop=2, scaled=1),
    "trail": dict(first=33, win1=1, loss1=1, lock=1, pull=1, stop=2, scaled=1),
    "timed": dict(first=50, day1=3, time_lift=1),
}
MODES = (*b.LABELS, "late_leader", "defer2", "defer6", "drop")
GROUPS = ("original", "fixed", "unified", "separate")
LIVES = tuple(range(5, 10))
SHAPE = tuple(len(s) for s in (GROUPS, FAST, SLOW, LIVES, simple.LEVELS))
META = tuple(product(GROUPS, FAST, SLOW, LIVES, simple.LEVELS))
FALLBACK = META.index(("original", "half24", "driftAtr", 7, 15))
ADDITIONAL = tuple(
    ((name, fast, slow, n, delta))
    for name, fast, slow, n, delta in META
    if name in ("original", "fixed")
    and fast == "half24"
    and (slow, n) in (("driftAtr", 7), ("atr50", 6))
    and delta == 15
)


def inputs():
    rows = suite.table("chosen", "balance")
    s = {}
    for name, g in rows[rows.metric.eq("smooth")].groupby("window"):
        s[name] = dict(
            original=(-1, -1),
            fixed=(b.FIXED, b.FIXED),
            **{r.kind: (int(r.slow), int(r.quick)) for r in g.itertuples()},
        )
    return s


def build(key, arguments, quotes):
    name, fast, slow, n, delta = arguments
    left, right = b.arms(key, "fast")
    ia, ib = quotes[name]
    a = b.breakout(left._replace(**SLOW[slow], life=n), ia)
    c = b.breakout(right._replace(**FAST[fast]), ib)
    return b.pair(key, a, c, delta)


@njit(cache=True)
def schedule(t, lo, g, path, p, side, counts):
    # 账本只在完全平仓后把该侧金额分到各次触发年龄；训练末仍在持有时不推测剩余部分。
    weight = 0.0
    dates = np.zeros(3, np.int32)
    ratio = np.array([p[13] / 100.0, p[17] / 100.0, 1 - (p[13] + p[17]) / 100.0])
    for i in range(len(g)):
        if not path[i, 24] or t.leg[int(path[i, 24]) - 1] != 0:
            continue
        if path[i, 7]:
            weight = path[i, 10] * g[i, 13 + side] / g[i - 1, 0]
            dates[:] = 0
        for j in range(3):
            if path[i, 28 + j] > 0:
                dates[j] = lo + i - int(path[i, 24]) + 1
        if path[i, 3]:
            for j in range(3):
                counts[dates[j]] += weight * ratio[j]


@njit(cache=True, parallel=True)
def exposure(t, lo, tr, book, keys, weights):
    counts = np.zeros((len(keys), 17))
    ev = np.zeros((len(t.day), 4), np.int32)
    for i in prange(len(keys)):
        a, c, k = keys[i]
        x, y = e.linked(
            t,
            book[a : a + 1],
            book[c : c + 1],
            np.zeros(1, np.int32),
            lo,
            len(t.day),
            0,
            0,
            ev,
            ev,
            tr,
        )
        g, _ = po.assemble(x, y, weights[k, lo:], True)
        schedule(t, lo, g, x, book[a], 0, counts[i])
        schedule(t, lo, g, y, book[c], 1, counts[i])
    return counts


def amounts(t, lo, tr, job):
    counts = exposure(t, lo, tr, *job)
    assert np.abs(counts[:, 0]).max() < 1.0e-10
    mass = counts.sum(axis=1)
    frac = counts / np.maximum(mass, 1.0e-11)[:, None]
    return dict(
        maximum=np.where(mass > 0, frac.max(axis=1), 1.0),
        most=frac.argmax(axis=1),
        day2=frac[:, 2],
        day6=frac[:, 6],
        diverse=1 / np.maximum(1.0e-10, (frac**2).sum(axis=1)),
        denominator=mass,
    )


def metrics(t, lo, tr, pairs, strict):
    job = co.packs(t, pairs)
    raw = []
    ids = None
    for k, (label, mode, ev) in enumerate(b.scenes(t, lo, tr, strict)):
        assert label == MODES[k]
        values, index = co.evaluate(t, lo, job, tr, mode, ev)
        if k == 0:
            ids = index
        raw.append(values)
    for field, flag in ((2, 4), (3, 102), (3, 106)):
        ev = e.blank(t)
        ev[:, field] = flag
        raw.append(co.evaluate(t, lo, job, tr, event=ev)[0])
    raw.append(simple.remove(t, lo, job, tr, ids))
    z = np.array(raw)
    assert z.shape == (len(MODES), len(pairs), len(co.FIELDS))
    age = amounts(t, lo, tr, job)
    delta = z[:, :, 0] - z[:, -1:, 0]
    score = 0.50 * delta.mean(axis=0) + 0.30 * delta.min(axis=0) + 0.20 * delta[0]
    score += 0.50 * np.clip(z[0, :, 8] - z[0, -1, 8], -0.30, 0.30) - 0.75 * (
        z[0, :, 10] - z[0, -1, 10]
    )
    frame = pd.DataFrame(
        dict(
            **age,
            quality=score,
            valid=(z[:, :, 4].min(axis=0) * 242 >= (len(t.day) - lo) * 8),
        )
    )
    for j, k in enumerate(co.FIELDS):
        frame[k] = z[0, :, j]
    for j, k in enumerate(MODES):
        frame[k + "_rel"] = delta[j]
        if k in ("joint", "late", "late_joint", "drop"):
            frame[k + "_gain"] = z[j, :, 1]
            frame[k + "_dd"] = z[j, :, 2]
    return frame


def robust(scores):
    values = scores.reshape((2, *SHAPE))
    group = 0.60 * values.mean(axis=(0, -1)) + 0.20 * values.min(axis=(0, -1))
    ans = group[..., None] + 0.20 * values.mean(axis=0)
    smooth = ans.copy()
    n = np.ones_like(smooth)
    for axis in (-2, -1):
        for k in (-1, 1):
            near = np.roll(ans, k, axis)
            strip = [slice(None)] * len(SHAPE)
            strip[axis] = 0 if k == 1 else -1
            near[tuple(strip)] = 0
            smooth += near
            n += 1
            n[tuple(strip)] -= 1
    return ans.ravel(), (smooth / n).ravel()


def kinds(f):
    strict = (f.top3 <= 0.30) & (f.maximum <= 0.40) & (f.day6 <= 0.25)
    relaxed = (f.top3 <= 0.35) & (f.maximum <= 0.50) & (f.day6 <= 0.35)
    free = f.slow_limit != 6
    part = f.quick.map(lambda v: bool(FAST[v].get("first", 0))) & f.slow.map(
        lambda v: bool(SLOW[v].get("first", 0))
    )
    # 5 日只可能是快侧上限，或慢侧最短上限；相同上限分开列账。
    unequal = f.slow_limit.ne(f.quick.map(lambda v: FAST[v]["life"]))
    return dict(
        any=f.ok,
        spread=strict,
        free=strict & free,
        loose=relaxed,
        off=free,
        carry=~free,
        original=f.plan.eq("original"),
        fixed=f.plan.eq("fixed"),
        split=part,
        base_spread=strict & f.plan.eq("original"),
        base_free=strict & free & f.plan.eq("original"),
        fixed_free=strict & free & f.plan.eq("fixed"),
        uniform=f.plan.eq("unified"),
        wide=f.plan.eq("separate"),
    ), unequal


def audit(t, tr, lo, p, row):
    g, v, a, c = e.view(t, p, t.day[lo], tr=tr)
    errors = [abs(v[k] - row[k]) for k in ("gain", "dd", "n", "win", "sharpe")]
    by_age = np.zeros(17)
    for ix, (arm, x) in enumerate(((p.left, a), (p.right, c))):
        for idx in np.flatnonzero(x[:, 3]):
            sig = int(x[idx, 24]) - 1
            if t.leg[sig] != 0:
                continue
            start = sig + 1 - lo
            w = x[start, 10] * g.iloc[start, 13 + ix] / g.nav.iloc[start - 1]
            for j, f in enumerate(
                (arm.first, arm.second, 100 - arm.first - arm.second)
            ):
                if f > 0:
                    days = np.flatnonzero(x[start:idx, 28 + j]) + 1
                    assert len(days) == 1
                    by_age[days[0]] += w * f * 0.01
    if by_age.sum():
        by_age /= by_age.sum()
        errors.extend(
            [
                abs(row.maximum - by_age.max()),
                abs(row.day6 - by_age[6]),
                abs(row.day2 - by_age[2]),
            ]
        )
    assert max(errors) < 1.0e-8, errors
    return max(errors)


def window(t, span, quotes):
    lo = t.day.searchsorted(span[0])
    t = short(t, t.day.searchsorted(span[1] or 20990101), physical=True)
    tr = d.atr(t)
    scores = {}
    for key in d.FAMILY:
        plans = [build(key, v, quotes) for v in META] + [d.baseline(key)]
        # 报价候选可能与固定或另一口径相同。只压缩完全相同的参数，所有网格索引单独保留。
        unique = {}
        ix = [unique.setdefault(p, len(unique)) for p in plans]
        assert ix[-1] == len(unique) - 1 and ix.count(ix[-1]) == 1
        scores[key] = (
            metrics(t, lo, tr, list(unique), span[0] != 20170101)
            .iloc[ix[:-1]]
            .reset_index(drop=True)
        )
    y = pd.DataFrame(META, columns="plan quick slow slow_limit share".split())
    y["id"] = np.arange(len(META))
    y["first"] = int(t.day[lo])
    y["last"] = int(t.day[-1])
    for col in ("maximum", "day6", "top3"):
        y[col] = np.maximum(*(g[col] for g in scores.values()))
    y["ok"] = np.logical_and(*(g.valid for g in scores.values()))
    raw = np.vstack([g.quality for g in scores.values()])
    y["raw"] = raw.mean(axis=0)
    y["pooled"], y["smooth"] = robust(raw)
    groups, different = kinds(y)
    coef = {}
    for key, g in scores.items():
        coef.update({key + "_" + col: g[col].values for col in g.columns})
    y = pd.concat([y, pd.DataFrame(coef)], axis=1)
    result = []
    for group, mask in groups.items():
        cand = y[y.ok & mask & different]
        for name in ("raw", "smooth"):
            pick = int(cand[name].idxmax()) if len(cand) else FALLBACK
            row = y.iloc[pick]
            result.append(
                dict(
                    kind=group,
                    metric=name,
                    eligible=len(cand),
                    fallback=int(not len(cand)),
                    **row.to_dict(),
                )
            )
    tests = []
    for key in d.FAMILY:
        for k in sorted(
            set(
                [0, FALLBACK, len(META) - 1]
                + [r["id"] for r in result if r["metric"] == "smooth"]
            )
        ):
            v = audit(t, tr, lo, build(key, META[k], quotes), scores[key].iloc[k])
            tests.append(dict(family=key, id=k, error=v))
    return result, y, tests


def run(env):
    d.verify("SPREAD_PLAN.md", PIN)
    quotes = inputs()
    entries = []
    grid = []
    validations = []
    coreset = []
    start = monotonic()
    for name, span in simple.bounds()[0].items():
        data, frame, tests = window(env.t, span, quotes[name])
        entries.extend(dict(window=name, **row) for row in data)
        grid.append(
            frame.assign(window=name)
            if name == "reg"
            else frame[
                ["id", "raw", "pooled", "smooth", "ok", "day6", "top3", "maximum"]
            ].assign(window=name)
        )
        validations.extend(dict(window=name, **v) for v in tests)
        coreset.extend(
            dict(window=name, **frame.iloc[META.index(z)].to_dict()) for z in ADDITIONAL
        )
        print("集中度与分批", name, round(monotonic() - start, 1), flush=True)
    selected = pd.DataFrame(entries)
    first = "window kind metric eligible fallback id first last plan quick slow slow_limit share maximum day6 top3 raw smooth KK_gain GK_gain KK_dd GK_dd KK_sharpe GK_sharpe".split()
    return dict(
        choices=selected[first],
        picked=selected,
        check=pd.DataFrame(validations),
        bank=pd.concat(grid, ignore_index=True),
        fixed=pd.DataFrame(coreset),
        rules=pd.DataFrame(META, columns="plan quick slow slow_limit share".split())
        .rename_axis("id")
        .reset_index(),
    ), {"bank", "fixed", "picked", "rules"}
