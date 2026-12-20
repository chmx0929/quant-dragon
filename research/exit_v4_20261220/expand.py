"""报价扩展。先在每个训练截止日前筛选独立代表，才组合两侧。"""

from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd

from . import design as d
from . import fast, grid
from . import offers as o


def marks(a, b):
    la = np.array([p.life for p in a])[:, None, None]
    lb = np.array([p.life for p in b])[None, :, None]
    xa = np.array([p.first > 0 for p in a])[:, None, None]
    xb = np.array([p.first > 0 for p in b])[None, :, None]
    fix = (
        np.array([o.group(p) == 0 for p in a])[:, None, None]
        & np.array([o.group(p) == 0 for p in b])[None, :, None]
    )
    away = (la != lb) & (la != 6) & (lb != 6)
    away = (
        away
        & np.array([6 not in d.scheduled(p) for p in a])[:, None, None]
        & np.array([6 not in d.scheduled(p) for p in b])[None, :, None]
    )
    return dict(
        main=away,
        whole=away & ~xa & ~xb,
        dynamic=away & ~xa & ~xb & ~fix,
        fixed=away & fix,
        split=away & (xa | xb),
        mixed=away & (xa ^ xb),
        both=away & xa & xb,
        stagger=away & ((la < 6) ^ (lb < 6)),
        one6=(la == 6) ^ (lb == 6),
        same=la == lb,
        equal=away & np.array([m == 50 and v == 0 for m, v, _ in o.ALLOCATION]),
        static=away & np.array([v == 0 for _, v, _ in o.ALLOCATION]),
        rotate=away & np.array([v != 0 for _, v, _ in o.ALLOCATION]),
    )


def proposals(matrix, a, b):
    """各组峰值及每个期限对、每对卖法与每档配比的综合代表。"""
    raw, ok = matrix.merit()
    mid = np.array([min(m, 100 - m) - abs(v) >= 25 for m, v, _ in o.ALLOCATION])
    mask = marks(a, b)
    main = ok & mask["main"] & mid
    chosen = {}

    def pick(name, s, m):
        pos = grid.peak(s, m)
        if pos is not None:
            chosen[name] = tuple(map(int, pos))

    for k, u in mask.items():
        pick("peak_" + k, raw, ok & u & mid)
    for name, score in (
        ("top", raw),
        ("gain", matrix.anchor[:, :, :, 0]),
        ("sr", matrix.anchor[:, :, :, 2]),
        ("stress", np.minimum.reduce(matrix.values)),
    ):
        pick(name, score, ok)
        pick(name + "_main", score, main)
    pick("centered", raw, ok & mid)
    pick("broad", raw, ok & mask["main"])
    z = np.where(main, raw, -np.inf)
    step = z.argmax(axis=2)
    best = z.max(axis=2)
    for group, fun, keys in (
        ("term", lambda p: p.life, o.LIFE),
        ("class", o.group, range(len(o.GROUP))),
    ):
        left = np.array(list(map(fun, a)))
        right = np.array(list(map(fun, b)))
        for first, second in product(keys, repeat=2):
            test = (
                (left[:, None] == first)
                & (right[None, :] == second)
                & np.isfinite(best)
            )
            ix = grid.peak(best, test)
            if ix:
                chosen[f"{group}_{first}_{second}"] = (*map(int, ix), int(step[ix]))
    for j in range(len(o.ALLOCATION)):
        loc = grid.peak(z[:, :, j], np.isfinite(z[:, :, j]))
        if loc:
            chosen[f"cash_{j}"] = (*map(int, loc), j)
    # 再留相异左右单仓，防止一个高峰重复占用全部反证位置。
    for k in ("main", "fixed", "dynamic", "mixed", "both"):
        u = np.where(mask[k][:, :, 0], best, -np.inf)
        for j in range(12):
            i = grid.peak(u, np.isfinite(u))
            if not i:
                break
            chosen[f"diff_{k}_{j}"] = (*map(int, i), int(step[i]))
            u[i[0], :] = -np.inf
            u[:, i[1]] = -np.inf
    info = dict(
        examined=raw.size,
        eligible=int(ok.sum()),
        main=int(main.sum()),
        positive=int(((raw > 0) & main).sum()),
        all_modes=int(((np.minimum.reduce(matrix.values) > 0) & main).sum()),
        q10=np.quantile(raw[main], 0.1),
        median=np.median(raw[main]),
        q90=np.quantile(raw[main], 0.9),
        q99=np.quantile(raw[main], 0.99),
    )
    assert chosen and len(chosen) > 10
    return chosen, {ix: raw[ix] for ix in chosen.values()}, info


def perturb(pair):
    yield "center", pair
    for sign in (-1, 1):
        for side, p in enumerate((pair.left, pair.right)):
            for k, jump in (
                ("life", 1),
                ("leader", 10),
                ("breakout", 10),
                ("life_b", 1),
                ("lift", 10),
            ):
                new = getattr(p, k) + jump * sign
                if new < int(k in ("life", "life_b")) or (k == "lift" and not p.wait):
                    continue
                r = p._replace(**{k: new})
                label = ("L" if not side else "R") + k + ("+" if sign > 0 else "-")
                yield (
                    label,
                    d.Pair(
                        r if not side else pair.left,
                        r if side else pair.right,
                        pair.middle,
                        pair.shift,
                        pair.span,
                    ),
                )
        if sign < 0 and min(pair.left.life, pair.right.life) == 1:
            continue
        yield (
            "both" + str(sign),
            d.Pair(
                pair.left._replace(life=pair.left.life + sign),
                pair.right._replace(life=pair.right.life + sign),
                pair.middle,
                pair.shift,
                pair.span,
            ),
        )
    yield "half", d.Pair(pair.left, pair.right)


def batch_eval(t, lo, tr, window, key, policies, base):
    legs = {}
    weights = {}
    ix = []
    for p in policies:
        a, c = (legs.setdefault(leg, len(legs)) for leg in (p.left, p.right))
        weight = weights.setdefault((p.middle, p.shift, p.span), len(weights))
        ix.append((a, c, weight))
    book = np.array(list(legs), float)
    idx = np.array(ix)
    unique, inv = np.unique(idx[:, :2], axis=0, return_inverse=True)
    results = []
    for stage, mode, ev in grid.scopes(t, lo, tr, window):
        z = fast.batch(t, book, lo, mode, ev, tr, tuple(weights))
        v = fast.specific(z.raw, z.months, z.weights, z.days, z.ids[unique])
        r = v[inv, idx[:, 2]]
        results.append(r)
        del z, v
    vals = np.array(results)
    diff = vals[:, :, 0] - np.array(base)[:, None, 0]
    scores = 0.5 * diff.mean(axis=0) + 0.3 * diff.min(axis=0) + 0.2 * diff[0]
    return scores, vals


def rank(t, lo, tr, window, key, a, b, menu, old, base):
    unique = list(dict.fromkeys(menu.values()))
    params = [d.Pair(a[i], b[j], *o.ALLOCATION[k]) for i, j, k in unique]
    variants = {}
    by = defaultdict(list)
    for p in params:
        for code, test in perturb(p):
            by[p].append((code, variants.setdefault(test, len(variants))))
    merit, vals = batch_eval(t, lo, tr, window, key, list(variants), base)
    rows = []
    log = []
    for ix, (p, place) in enumerate(zip(params, unique, strict=True)):
        codes, pos = zip(*by[p], strict=True)
        loc = pos[0]
        s = merit[list(pos)]
        np.testing.assert_allclose(s[0], old[place], atol=1.0e-10, rtol=1.0e-10)
        for code, i in zip(codes, pos, strict=True):
            log.append(
                dict(
                    window=window,
                    family=key,
                    candidate=ix,
                    test=code,
                    score=merit[i],
                    **dict(zip(fast.COLUMNS[1:], vals[0, i, 1:], strict=True)),
                )
            )
        rows.append(
            dict(
                window=window,
                family=key,
                candidate=ix,
                idx_a=place[0],
                idx_b=place[1],
                weight=place[2],
                left=o.GROUP[o.group(p.left)],
                right=o.GROUP[o.group(p.right)],
                la=p.left.life,
                lb=p.right.life,
                middle=p.middle,
                shift=p.shift,
                span=p.span,
                raw=s[0],
                smooth=s.mean(),
                low=s.min(),
                p20=np.quantile(s, 0.2),
                **dict(zip(fast.COLUMNS[1:], vals[0, loc, 1:], strict=True)),
                **{
                    stage: v
                    for stage, v in zip(
                        d.METHODS, vals[:, loc, 0] - np.array(base)[:, 0], strict=True
                    )
                },
            )
        )
    candidates = pd.DataFrame(rows)
    best = {
        k: unique.index(ix)
        for k, ix in menu.items()
        if not k.startswith(("term_", "class_", "cash_", "diff_"))
    }
    sets = marks(a, b)
    for name, mask in sets.items():
        ids = [
            i
            for i, loc in enumerate(unique)
            if np.broadcast_to(mask, (len(a), len(b), len(o.ALLOCATION)))[loc]
            and min(params[i].middle, 100 - params[i].middle) - abs(params[i].shift)
            >= 25
        ]
        if ids:
            best[name] = int(candidates.loc[ids, "smooth"].idxmax())
            if name in ("main", "split", "whole", "mixed"):
                best[name + "_low"] = int(candidates.loc[ids, "low"].idxmax())
                best[name + "_q"] = int(candidates.loc[ids, "p20"].idxmax())
    rows = [dict(kind=kind, **rows[i]) for kind, i in best.items()]
    return rows, candidates, log


def run(t):
    d.verify("EXPAND_PLAN.md", o.PIN)
    started = monotonic()
    banks = [o.design(i) for i in range(3)]
    records = []
    log = []
    population = []
    chosen = []
    stream = []
    test = []
    choices = []
    trials = []
    digest = []
    for window in d.DATES:
        z, lo = d.b.train(t, window)
        tr = d.atr(z)
        plans = []
        for arm, space in enumerate(banks):
            p, menu, items = o.choose(z, lo, tr, window, arm, space)
            plans.append(p)
            choices.extend(menu)
            trials.extend(items)
            population.extend(
                dict(
                    window=window,
                    idx=i,
                    group=o.GROUP[o.group(leg)],
                    **d.original_fields(leg),
                )
                for i, leg in enumerate(p)
            )
        print(
            window,
            list(map(len, plans)),
            round(monotonic() - started, 1),
            "s",
            flush=True,
        )
        for key, (first, second) in d.FAMILY.items():
            a, b = plans[first], plans[second]
            combined = np.array(a + b, float)
            matrix = grid.Matrix()
            for stage, mode, ev in grid.scopes(z, lo, tr, window):
                base = grid.reference(z, lo, key, mode, ev, tr)
                batch = fast.batch(z, combined, lo, mode, ev, tr, o.ALLOCATION)
                v = fast.grid(batch, np.arange(len(a)), len(a) + np.arange(len(b)))
                diff = matrix.add(v, base, batch.days)
                digest.append(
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
                del batch, v
            menu, merit, notes = proposals(matrix, a, b)
            base = matrix.base
            del matrix
            selected, short, neighbors = rank(
                z, lo, tr, window, key, a, b, menu, merit, base
            )
            for record in selected:
                if record["kind"] in (
                    "main",
                    "fixed",
                    "split",
                    "dynamic",
                    "whole",
                    "mixed",
                    "main_low",
                    "peak_main",
                    "both",
                ):
                    pair = d.Pair(
                        a[record["idx_a"]],
                        b[record["idx_b"]],
                        *o.ALLOCATION[record["weight"]],
                    )
                    for j, (stage, mode, ev) in enumerate(
                        grid.scopes(z, lo, tr, window)
                    ):
                        result = grid.reference(z, lo, key, mode, ev, tr, pair)
                        np.testing.assert_allclose(
                            result[0] - base[j][0],
                            record[stage],
                            atol=1.0e-10,
                            rtol=1.0e-10,
                        )
                        test.append(
                            dict(
                                window=window,
                                family=key,
                                kind=record["kind"],
                                stage=stage,
                                actual=mode,
                                **dict(zip(fast.COLUMNS, result, strict=True)),
                            )
                        )
            records.append(
                dict(
                    window=window,
                    family=key,
                    left=len(a),
                    right=len(b),
                    weights=len(o.ALLOCATION),
                    representatives=len(short),
                    **notes,
                )
            )
            chosen.extend(selected)
            stream.append(short)
            log.extend(neighbors)
            print(
                window,
                key,
                len(short),
                round(monotonic() - started, 1),
                "s",
                flush=True,
            )
    return dict(
        broad=pd.DataFrame(chosen),
        volumes=pd.DataFrame(records),
        offers=pd.DataFrame(population),
        buckets=pd.DataFrame(trials),
        digest=pd.DataFrame(digest),
        seeds=pd.DataFrame(choices),
        candidates=pd.concat(stream),
        sensitivity=pd.DataFrame(log),
        check=pd.DataFrame(test),
    ), {"offers", "seeds", "sensitivity", "candidates", "buckets", "check"}
