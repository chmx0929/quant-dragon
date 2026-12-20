"""时间冻结和事后排序严格分列。所有候选最终交还原逐日账户逐笔重算。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.board_v4_20261220.accounts import brief

from .designs import (
    D2,
    MAIN,
    NP,
    NS,
    NW,
    PRICES,
    WEIGHTS,
    G,
    R,
    S,
    V,
    codes,
    decode,
    encode,
)
from .sweep import Grid, Local

EPS = 1e-10
WINDOWS = (
    ("Pre", 20170101, 20230101),
    ("Post24", G, 20250101),
    ("Post25", G, 20260101),
    ("Main", MAIN, 0),
    ("Recent", R, 0),
    ("Stable", G, 0),
)


def stats(res, base):
    v = res.metrics
    gain = v[:, :, 0]
    dd = v[:, :, 1]
    good = gain > base["gain"] + EPS
    safer = dd < base["dd"] - EPS
    win = res.win[:, None] >= base["win"] - EPS
    score = v[:, :, 2] > base["score"] + EPS
    return (
        dict(
            n=gain.size,
            more=good.sum(),
            safer=safer.sum(),
            both=(good & safer).sum(),
            all3=(good & safer & win).sum(),
            higher_score=score.sum(),
        ),
        np.stack([good & safer, good & safer & win, score]),
    )


def compact(res):
    """同一报价、持仓、退出规则的全部仓位取极值和汇总，记录最优点。"""
    v = res.metrics
    table = pd.DataFrame(PRICES, columns=D2._fields[:7])
    score = v[:, :, 2]
    which = score.argmax(axis=1)
    table["highest"] = np.arange(NP) * NW + which
    table["win"] = res.win
    table["n"] = res.counts[:, 1]
    table["upper"] = score.max(axis=1)
    table["center"] = score[:, encode(D2) % NW]
    table["best_gain"] = v[np.arange(NP), which, 0]
    table["best_dd"] = v[np.arange(NP), which, 1]
    table["median_gain"] = np.median(v[:, :, 0], axis=1)
    table["median_dd"] = np.median(v[:, :, 1], axis=1)
    table["exceeds_D2"] = (score > res.row(encode(D2))["score"] + EPS).sum(axis=1)
    return table


def structure(res):
    """把其他参数一对一固定，只比较 W 相对 D2 的当前一项变化。"""
    data = []
    action = tuple(codes()[k] for k in ("D2", "A", "P", "E"))
    d2 = decode(action[0])
    sizes = pd.DataFrame(WEIGHTS, columns=D2._fields[7:])
    prices = pd.DataFrame(PRICES, columns=D2._fields[:7])
    for label, idx in zip(("A", "P", "E"), action[1:], strict=True):
        test = decode(idx)
        tab = sizes if label == "A" else prices
        cols = [k for k in tab if getattr(test, k) != getattr(d2, k)]
        if label == "A":
            cols = list(sizes)

        def positions(r):
            q = np.stack([tab[k].to_numpy() == getattr(r, k) for k in cols])
            return np.flatnonzero(q.all(axis=0))

        left = positions(d2)
        right = positions(test)
        np.testing.assert_array_equal(
            tab.drop(columns=cols).values[left], tab.drop(columns=cols).values[right]
        )
        a = res.metrics
        if label == "A":
            b = a[:, left, :].reshape(-1, 4)
            t = a[:, right, :].reshape(-1, 4)
            w = np.zeros(len(t), float)
        else:
            b = a[left, :, :].reshape(-1, 4)
            t = a[right, :, :].reshape(-1, 4)
            w = np.repeat(res.win[right] - res.win[left], NW)
        rel = (1.0 + t[:, 0]) / (1.0 + b[:, 0]) - 1
        dd = t[:, 1] - b[:, 1]
        score = t[:, 2] - b[:, 2]
        data.append(
            dict(
                start=res.start,
                mode=res.mode,
                change=label,
                n=len(t),
                more=(rel > EPS).sum(),
                less=(rel < -EPS).sum(),
                safer=(dd < -EPS).sum(),
                deeper=(dd > EPS).sum(),
                higher_win=(w > EPS).sum(),
                better=(score > EPS).sum(),
                all3=((rel > EPS) & (dd < -EPS) & (w >= -EPS)).sum(),
                median=np.median(rel),
                q10=np.quantile(rel, 0.1),
                q90=np.quantile(rel, 0.9),
                median_dd=np.median(dd),
                median_score=np.median(score),
            )
        )
    return data


def formula(record):
    return {**dict(id=record), **decode(record)._asdict()}


def run(lab, q):
    grid = Grid(lab)
    smoothing = Local()
    selected = codes()
    tables = {}
    checks = []
    choices = []
    top = []
    combined = {}
    pairs = []
    neighbors = []
    fixed = []
    joint = None
    for label, start, stop in WINDOWS:
        last = lab.days[lab.days.searchsorted(stop or 20990101) - 1]
        print(f"回放 {label}，起点 {start}，最后交易日 {last}", flush=True)
        match = grid.evaluate(start, stop)
        direct = grid.evaluate(start, stop, "direct")
        if start == R:
            np.testing.assert_array_equal(match.metrics, direct.metrics)
            np.testing.assert_array_equal(match.counts, direct.counts)
        for res in (match, direct):
            grid.test(res)
            for bench in (V, S, "D2", "W"):
                base = brief(q[bench], start, res.mode, stop or None)
                rec, bits = stats(res, base)
                checks.append(
                    dict(
                        window=label,
                        start=start,
                        stop=stop,
                        mode=res.mode,
                        base=bench,
                        **rec,
                    )
                )
                if not stop and res.mode == "matched":
                    if bench not in combined:
                        combined[bench] = bits
                    else:
                        combined[bench] &= bits
            for field, col in (("max_gain", 0), ("score", 2), ("guarded", 3)):
                idx = smoothing.best(res.metrics[:, :, col])
                top.append(
                    dict(
                        window=label,
                        mode=res.mode,
                        criterion=field,
                        **formula(idx),
                        **res.row(idx),
                    )
                )
            if not stop:
                pairs.extend(structure(res))
        delta = np.minimum(match.relative(), direct.relative())
        smooth = smoothing.blur(delta)
        idx = smoothing.best(smooth)
        anchor = codes()
        winner = max(
            anchor, key=lambda k: (round(delta.ravel()[anchor[k]], 12), -len(k))
        )
        for tag, i in anchor.items():
            fixed.append(
                dict(
                    window=label,
                    tag=tag,
                    id=i,
                    selected=tag == winner,
                    guarded_diff=delta.ravel()[i],
                    matched=match.row(i)["guarded"],
                    direct=direct.row(i)["guarded"],
                )
            )

        def note(name, i, source, local=None):
            selected[name] = i
            info = dict(
                tag=name,
                rule=source,
                window=label,
                first=start,
                stop=stop,
                **formula(i),
                gap=delta.ravel()[i],
                neighborhood=smooth.ravel()[i],
                joint=local,
                matched_score=match.row(i)["score"],
                matched_gain=match.row(i)["gain"],
                matched_dd=match.row(i)["dd"],
                direct_gain=direct.row(i)["gain"],
                direct_dd=direct.row(i)["dd"],
            )
            choices.append(info)
            for point in smoothing.neighbors(i):
                neighbors.append(
                    dict(
                        tag=name,
                        window=label,
                        **formula(point),
                        center=i == point,
                        raw=delta.ravel()[point],
                        matched=match.row(point)["gain"],
                        direct=direct.row(point)["gain"],
                        dd=match.row(point)["dd"],
                        win=match.row(point)["win"],
                    )
                )

        note(label, idx, "past" if stop else "retrospective")
        if stop:
            note(label + "_fixed", anchor[winner], "past_8")
        else:
            joint = delta.copy() if joint is None else np.minimum(joint, delta)
            if start == G:
                for name, fld in [("Best", 2), ("Max", 0)]:
                    note(
                        name, smoothing.best(match.metrics[:, :, fld]), "retrospective"
                    )
                score = smoothing.blur(joint)
                ix = smoothing.best(score)
                note("Balance", ix, "retrospective", float(score.ravel()[ix]))
                extra, lean, guard = constrained(match, direct, smooth)
                tables.update(extra)
                note("Lean", lean, "retrospective")
                note("Guard", guard, "retrospective")
                tables["price_groups"] = compact(match)
                tables["size_groups"] = pd.DataFrame(
                    WEIGHTS, columns=D2._fields[7:]
                ).assign(
                    med_gain=np.median(match.metrics[:, :, 0], axis=0),
                    med_dd=np.median(match.metrics[:, :, 1], axis=0),
                    med_score=np.median(match.metrics[:, :, 2], axis=0),
                    best_score=np.max(match.metrics[:, :, 2], axis=0),
                )
        grid.test(match, [i for k, i in selected.items()])
        grid.test(direct, [i for k, i in selected.items()])
        match = direct = delta = smooth = None
    joint_stats = [
        dict(
            base=tag,
            n=NS,
            both=arr[0].sum(),
            all3=arr[1].sum(),
            higher_score=arr[2].sum(),
        )
        for tag, arr in combined.items()
    ]
    tables.update(
        fixed_selection=pd.DataFrame(fixed),
        selection=pd.DataFrame(choices),
        extremes=pd.DataFrame(top),
        reach=pd.DataFrame(checks),
        joint=pd.DataFrame(joint_stats),
        perturb=pd.DataFrame(neighbors),
        sweep_check=pd.DataFrame(grid.verification),
        switch_pairs=pd.DataFrame(pairs),
    )
    return tables, selected


def constrained(match, direct, smooth):
    """已知注册制后结果才增加的风险上限比较，不进入训练选择。"""
    d2 = match.row(encode(D2))
    win = match.win[:, None]
    high = match.metrics[:, :, 0] > d2["gain"] + EPS
    low = match.metrics[:, :, 1] < d2["dd"] - EPS
    approved = high & low & (win >= d2["win"] - EPS)
    ix = np.flatnonzero(approved)
    assert len(ix) > 0
    inside = []
    for i in ix:
        raw = match.row(i)
        other = direct.row(i)
        inside.append(
            dict(
                **formula(i),
                **raw,
                only_gain=other["gain"],
                only_dd=other["dd"],
                near=smooth.ravel()[i],
            )
        )
    w = match.metrics[:, :, 2].ravel()
    score = ix[np.argmax(w[ix])]
    guard = ix[np.argmax(smooth.ravel()[ix])]
    rows = []
    for require in (False, True):
        for level in [0.05, 0.055, 0.06, d2["dd"], 0.065, 0.07, 0.075, 0.08, 0.10, 1.0]:
            eligible = match.metrics[:, :, 1] <= level + EPS
            if require:
                eligible &= win >= d2["win"] - EPS
            n = int(eligible.sum())
            for label, col in [("return", 0), ("score", 2)]:
                key = dict(win_at_least=require, dd_bound=level, order=label, points=n)
                if not n:
                    rows.append(key)
                    continue
                idx = np.where(eligible, match.metrics[:, :, col], -np.inf).argmax()
                rows.append(dict(**key, **formula(idx), **match.row(idx)))
    points = []
    unique, inverse = np.unique(match.counts[:, :2], axis=0, return_inverse=True)
    for pair, idx in enumerate(unique):
        subset = np.flatnonzero(inverse == pair)
        val = match.metrics[subset]
        for label, col in (
            ("gain", val[:, :, 0]),
            ("dd", -val[:, :, 1]),
            ("score", val[:, :, 2]),
        ):
            i, j = divmod(int(col.argmax()), NW)
            pos = int(subset[i] * NW + j)
            points.append(dict(order=label, **formula(pos), **match.row(pos)))
    return (
        {
            "dominant": pd.DataFrame(inside),
            "frontier": pd.DataFrame(rows),
            "by_win": pd.DataFrame(points),
        },
        int(score),
        int(guard),
    )
