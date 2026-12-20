"""收盘状态决定退出的最早和最晚时间。比较原时钟、变体和定时部分卖出。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd

from . import design as d
from . import engine as e
from . import expand, fast, grid
from . import offers as o

PIN = "f1e3312f80e6e70fef6abad85fa0c79f46ecfdb61d72cf4a183373deac017e34"
UPPER = (5, 7, 8, 9, 10)
LOWER = (2, 3, 4, 5)
SPAN = {
    1: (1, 2, 3, 4),
    2: (2, 3, 4),
    3: (2, 3, 4, 5),
    4: (1,),
    5: (1,),
    6: (1,),
    7: (1, 2, 3, 4, 5),
}
TRIMS = (
    {},
    dict(stop=6, pull=4, lock=8),
    dict(first=33, day1=2, time_lift=1),
    dict(first=50, day1=2, time_lift=1),
    dict(first=67, day1=2, time_lift=1),
    dict(first=50, win1=5),
    dict(first=50, win1=1, loss1=1, scaled=1, stop=2),
    dict(first=50, loss1=4, win1=8),
    dict(first=33, win1=5, second=34, win2=10),
)
RATES = (*d.METHODS, "pause6")


def scopes(t, lo, tr, window):
    yield from grid.scopes(t, lo, tr, window)
    shock = e.blank(t)
    shock[:, 3] = 106
    yield "pause6", "matched", shock


def design(arm):
    prices = [d.template(arm, k) for k in d.QUOTES]
    prices.extend(
        [
            prices[0]._replace(leader=60, breakout=0, trail_b=4),
            prices[1]._replace(leader=50),
            prices[0]._replace(leader=75, breakout=25),
            prices[2]._replace(leader=40, breakout=10),
            prices[1]._replace(breakout=50, life_b=5, trail_b=1),
        ]
    )
    plans = []
    groups = {}
    for n, p, spec in product(UPPER, prices, TRIMS):
        u = p._replace(life=n, **spec)
        for clock, opts in {0: (0,), **SPAN}.items():
            cell = groups.setdefault((n, clock, bool(u.first)), [])
            for start, span, lift in product(
                LOWER if clock else (0,), opts, (0, 1) if clock else (0,)
            ):
                if start >= n or (clock in (1, 2, 3) and span > start):
                    continue
                cell.append(len(plans))
                plans.append(
                    u._replace(clock=clock, start=start, lookback=span, clock_lift=lift)
                )
    assert len(set(plans)) == len(plans)
    return plans, {k: np.array(a) for k, a in groups.items()}


def solos(t, lo, tr, window, space):
    book, groups = space
    values = np.array(book, float)
    z = np.array(
        [
            o.solo(t, values, lo, *d.scene(mode), ev, tr)
            for name, mode, ev in scopes(t, lo, tr, window)
        ]
    )
    allow = z[:, :, 4].min(axis=0) * 242 >= (len(t.day) - lo) * 8
    s = z[:, :, 0]
    score = 0.5 * s.mean(axis=0) + 0.3 * s.min(axis=0) + 0.2 * s[0]
    rows = []
    picks = []
    for k, indices in groups.items():
        arr = indices[allow[indices]]
        choices = []
        if len(arr):
            best = arr[np.argmax(score[arr])]
            choices.append(best)
            for mask in (
                values[arr, 1] != values[best, 1],
                values[arr, 24] != values[best, 24],
                values[arr, 26] != values[best, 26],
            ):
                v = arr[mask]
                if len(v):
                    choices.append(v[np.argmax(score[v])])
            choices.extend(
                [arr[np.argmax(s[0, arr])], arr[np.argmax(s[:, arr].min(axis=0))]]
            )
        ids = list(dict.fromkeys(choices))
        picks.extend(ids)
        rows.append(
            dict(
                window=window,
                arm=book[0].arm,
                life=k[0],
                clock=k[1],
                split=k[2],
                examined=len(indices),
                qualified=len(arr),
                kept=len(ids),
                center=np.median(score[arr]) if len(arr) else np.nan,
                best=score[ids[0]] if ids else np.nan,
            )
        )
    plans = [book[i] for i in picks]
    assert len(plans) == len(set(plans))
    return plans, rows


def source(t, lo, tr, window, policies, base):
    ids = {}
    weights = {}
    triples = []
    for p in policies:
        i, j = (ids.setdefault(r, len(ids)) for r in (p.left, p.right))
        k = weights.setdefault((p.middle, p.shift, p.span), len(weights))
        triples.append((i, j, k))
    u = np.array(triples)
    pairs, idx = np.unique(u[:, :2], axis=0, return_inverse=True)
    scores = []
    for stage, mode, ev in scopes(t, lo, tr, window):
        batch = fast.batch(
            t, np.array(list(ids), float), lo, mode, ev, tr, tuple(weights)
        )
        v = fast.specific(
            batch.raw, batch.months, batch.weights, batch.days, batch.ids[pairs]
        )
        scores.append(v[idx, u[:, 2]])
        del batch, v
    vals = np.array(scores)
    diff = vals[:, :, 0] - np.array(base)[:, None, 0]
    return 0.5 * diff.mean(axis=0) + 0.3 * diff.min(axis=0) + 0.2 * diff[0], vals


def perturb(pair):
    yield from expand.perturb(pair)
    for i, p in enumerate((pair.left, pair.right)):
        if not p.clock:
            continue
        for key in ("start", "lookback"):
            if key == "lookback" and p.clock in (4, 5, 6):
                continue
            for j in (-1, 1):
                new = getattr(p, key) + j
                if new < 1:
                    continue
                u = p._replace(**{key: new})
                alt = d.Pair(
                    u if i == 0 else pair.left,
                    u if i == 1 else pair.right,
                    pair.middle,
                    pair.shift,
                    pair.span,
                )
                yield f"{i}{key}{j}", alt


def shortlist(matrix, a, b):
    raw, ok = matrix.merit()
    main = (
        ok
        & expand.marks(a, b)["main"]
        & np.array([min(m, 100 - m) - abs(v) >= 25 for m, v, _ in o.ALLOCATION])
    )
    first = np.array([p.clock for p in a])[:, None]
    second = np.array([p.clock for p in b])[None, :]
    split = (
        np.array([p.first > 0 for p in a])[:, None].astype(int)
        + np.array([p.first > 0 for p in b])[None, :]
    )
    at_least = (first + second) > 0
    both = (first * second) > 0
    main &= at_least[:, :, None]
    picked = {}

    def add(label, v, mask):
        ix = grid.peak(v, mask)
        if ix:
            picked[label] = tuple(map(int, ix))

    masks = dict(
        main=at_least,
        whole=split == 0,
        split=split > 0,
        mixed=split == 1,
        both=split == 2,
        dual=both,
        single=~both,
        dual_whole=both & (split == 0),
        dual_split=both & (split > 0),
    )
    for name, mask in masks.items():
        add("peak_" + name, raw, main & mask[:, :, None])
    for label, s in (
        ("raw", raw),
        ("worst", np.minimum.reduce(matrix.values)),
        ("gain", matrix.anchor[:, :, :, 0]),
        ("sr", matrix.anchor[:, :, :, 2]),
    ):
        add("high_" + label, s, ok)
        add("main_" + label, s, main)
    v = np.where(main, raw, -np.inf)
    for k in range(v.shape[2]):
        pos = grid.peak(v[:, :, k], main[:, :, k])
        if pos:
            picked[f"cash_{k}"] = (*map(int, pos), k)
    funds = v.argmax(axis=2)
    best = v.max(axis=2)

    def add_best(label, use):
        ix = grid.peak(best, use & np.isfinite(best))
        if ix:
            picked[label] = (*map(int, ix), int(funds[ix]))

    for i, j in product(range(8), repeat=2):
        add_best(f"c_{i}_{j}", (first == i) & (second == j))
    left = np.array([p.life for p in a])[:, None]
    right = np.array([p.life for p in b])[None, :]
    for i, j in product(UPPER, repeat=2):
        add_best(f"pair_{i}_{j}", (left == i) & (right == j))
    for level in (0, 1, 2):
        m = (split == level) & np.isfinite(best)
        for k in range(20):
            ix = grid.peak(best, m)
            if not ix:
                break
            picked[f"ind_{level}_{k}"] = (*map(int, ix), int(funds[ix]))
            m[ix[0], :] = False
            m[:, ix[1]] = False
    detail = dict(
        total=ok.size,
        qualified=int(ok.sum()),
        main=int(main.sum()),
        positive=int((v > 0).sum()),
        every=int((main & (np.minimum.reduce(matrix.values) > 0)).sum()),
        q10=np.quantile(v[main], 0.1),
        q50=np.median(v[main]),
        q90=np.quantile(v[main], 0.9),
        q99=np.quantile(v[main], 0.99),
    )
    valid = {
        k: [ix for ix in dict.fromkeys(picked.values()) if main[ix] and mask[ix[:2]]]
        for k, mask in masks.items()
    }
    return picked, {ix: raw[ix] for ix in picked.values()}, detail, valid


def rank(t, lo, tr, window, key, a, b, base, listed):
    picked, scores, detail, valid = listed
    unique = list(scores)
    policies = [d.Pair(a[i], b[j], *o.ALLOCATION[k]) for i, j, k in unique]
    variants = {}
    anchors = []
    for p in policies:
        anchors.append(
            [(name, variants.setdefault(v, len(variants))) for name, v in perturb(p)]
        )
    merit, vals = source(t, lo, tr, window, list(variants), base)
    log = []
    rows = []
    for j, p in enumerate(policies):
        points = anchors[j]
        loc = points[0][1]
        s = merit[[i for _, i in points]]
        np.testing.assert_allclose(s[0], scores[unique[j]], atol=1.0e-10)
        for name, i in points:
            log.append(
                dict(
                    window=window,
                    family=key,
                    candidate=j,
                    test=name,
                    score=merit[i],
                    **dict(zip(fast.COLUMNS[1:], vals[0, i, 1:], strict=True)),
                )
            )
        rows.append(
            dict(
                window=window,
                family=key,
                candidate=j,
                idx_a=unique[j][0],
                idx_b=unique[j][1],
                weight=unique[j][2],
                la=p.left.life,
                lb=p.right.life,
                clock_a=p.left.clock,
                clock_b=p.right.clock,
                first_a=p.left.first,
                first_b=p.right.first,
                middle=p.middle,
                shift=p.shift,
                span=p.span,
                raw=s[0],
                smooth=s.mean(),
                p20=np.quantile(s, 0.2),
                low=s.min(),
                **dict(zip(fast.COLUMNS[1:], vals[0, loc, 1:], strict=True)),
                **dict(zip(RATES, vals[:, loc, 0] - np.array(base)[:, 0], strict=True)),
            )
        )
    selected = {
        k: unique.index(ix)
        for k, ix in picked.items()
        if k.startswith(("peak_", "high_", "main_"))
    }
    for name, ix in valid.items():
        indices = [unique.index(v) for v in ix]
        if not indices:
            continue
        for col in ("smooth", "low", "p20"):
            winner = max(indices, key=lambda idx: rows[idx][col])
            selected[name + ("_" + col if col != "smooth" else "")] = winner
    params = []
    for k, j in selected.items():
        params.append(dict(kind=k, **rows[j]))
        if k in (
            "main",
            "peak_main",
            "dual",
            "split",
            "whole",
            "main_low",
            "mixed",
            "both",
        ):
            for n, (stage, mode, ev) in enumerate(scopes(t, lo, tr, window)):
                r = grid.reference(t, lo, key, mode, ev, tr, policies[j])
                np.testing.assert_allclose(
                    r[0] - base[n][0], rows[j][stage], atol=1.0e-10
                )
    return params, rows, log, detail


def run(t):
    d.verify("CLOCK_PLAN.md", PIN)
    started = monotonic()
    banks = [design(i) for i in range(3)]
    catalog = []
    buckets = []
    choice = []
    trace = []
    summary = []
    proof = []
    short = []
    for window in d.DATES:
        z, lo = d.b.train(t, window)
        tr = d.atr(z)
        pool = []
        for arm, space in enumerate(banks):
            plans, groups = solos(z, lo, tr, window, space)
            pool.append(plans)
            buckets.extend(groups)
            catalog.extend(
                dict(window=window, idx=i, **r._asdict()) for i, r in enumerate(plans)
            )
        print(
            window,
            list(map(len, pool)),
            round(monotonic() - started, 1),
            "s",
            flush=True,
        )
        for key, (i, j) in d.FAMILY.items():
            a, b = pool[i], pool[j]
            matrix = grid.Matrix()
            for stage, mode, ev in scopes(z, lo, tr, window):
                base = grid.reference(
                    z, lo, key, mode, e.blank(z) if stage == "pause6" else ev, tr
                )
                batch = fast.batch(
                    z, np.array(a + b, float), lo, mode, ev, tr, o.ALLOCATION
                )
                v = fast.grid(batch, np.arange(len(a)), len(a) + np.arange(len(b)))
                diff = matrix.add(v, base, batch.days)
                proof.append(
                    dict(
                        window=window,
                        family=key,
                        stage=stage,
                        actual=mode,
                        paths=len(batch.raw),
                        positions=diff.size,
                        digest=sha256(np.rint(diff * 1.0e8).astype("<i8")).hexdigest(),
                    )
                )
                del v, batch
            listed = shortlist(matrix, a, b)
            basic = matrix.base
            del matrix
            params, rows, log, detail = rank(
                z, lo, tr, window, key, a, b, basic, listed
            )
            choice.extend(params)
            short.extend(rows)
            trace.extend(log)
            summary.append(
                dict(
                    window=window,
                    family=key,
                    left=len(a),
                    right=len(b),
                    weights=len(o.ALLOCATION),
                    representatives=len(rows),
                    **detail,
                )
            )
            print(
                window, key, len(rows), round(monotonic() - started, 1), "s", flush=True
            )
    return dict(
        timers=pd.DataFrame(choice),
        volumes=pd.DataFrame(summary),
        proof=pd.DataFrame(proof),
        options=pd.DataFrame(catalog),
        shortlist=pd.DataFrame(short),
        groups=pd.DataFrame(buckets),
        tests=pd.DataFrame(trace),
    ), {"options", "groups", "shortlist", "tests"}
