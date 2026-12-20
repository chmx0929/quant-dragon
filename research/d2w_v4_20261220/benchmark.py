"""专项核对在三个起点均胜过 v4 的 487 个格点。选法为事后补充，不回馈原研究。"""

from __future__ import annotations

import hashlib
from itertools import product
from unittest.mock import patch

import numpy as np
import pandas as pd

from research.auction_v4_20261219.fills import replay
from research.board_v4_20261220.accounts import brief, daily, ledger, split
from research.ladder_v4_20261220 import minutes

from . import edge, execution, influence
from .defensive import SCENES, local_fast
from .designs import D2, HERE, MAIN, NS, G, R, S, V, decode
from .selection import EPS, formula, stats
from .sweep import Grid, Local

GROUP = (V, S, "D2", "W", "Screen")
PIN = "46a4846fbaf5e793fc5b9215228714bdca213a5ae0a29bb69c4488376bf980c5"


def matched(lab, q):
    grid = Grid(lab)
    feasible = np.ones(NS, bool)
    for start in (MAIN, G, R):
        result = grid.evaluate(start)
        _, cells = stats(result, brief(q[V], start))
        feasible &= cells[1].ravel()
        del result, cells
    assert feasible.sum() == 487
    return np.flatnonzero(feasible)


def test(item, start, mode, cache):
    b, r, _ = item[1]
    if mode == "five":
        z, missing = replay(b, start, r, "five", cache)
        shock = np.zeros((len(b.days), 3))
        for row in missing:
            shock[b.days.searchsorted(row["day"]), row["slot"]] = 1.0
        f = b.run(start, r, shock=shock)
        assert abs(z["gain"] - f[-1, 0] + 1) < 1e-10
    else:
        f = b.run(start, r, mode)
    returns = (
        f[f[:, 3] > 0, 0] / f[np.flatnonzero(f[:, 10])[: int(f[:, 3].sum())] - 1, 0]
    )
    top = np.log(np.maximum(1.0, np.sort(returns)[-2:])).sum()
    w = int(f[:, 4].sum())
    n = int(f[:, 3].sum())
    dd = f[:, 2].max()
    score = (
        242.0 / len(f) * (np.log(f[-1, 0]) - top)
        + 0.65 * ((w + 5) / (n + 10) - 0.5)
        - 0.8 * dd
    )
    digest = hashlib.sha256(f[:, 0].round(10).astype("<f8").tobytes()).hexdigest()
    return dict(
        gain=f[-1, 0] - 1,
        dd=dd,
        win=w / max(n, 1),
        n=n,
        w=w,
        score=score,
        held=int(f[-1, 6]),
        path=digest,
    )


def measure(variants, q, start, mode, cache):
    ref = test(q[V], start, mode, cache)
    data = []
    for j, item in variants.items():
        a = test(item, start, mode, cache)
        gain = (1 + a["gain"]) / (1 + ref["gain"]) - 1
        lower = a["dd"] - ref["dd"]
        wins = a["win"] - ref["win"]
        data.append(
            dict(
                id=j,
                start=start,
                mode=mode,
                relative=gain,
                delta_dd=lower,
                delta_win=wins,
                gap=a["score"] - ref["score"],
                all3=a["gain"] > ref["gain"] + EPS and lower < -EPS and wins >= -EPS,
                **a,
            )
        )
    return pd.DataFrame(data)


def scan(lab, q, candidates, cache):
    items = {i: lab.make(decode(i)) for i in candidates}
    results = []
    for start, mode in product((G, MAIN, R), SCENES):
        part = measure(items, q, start, mode, cache)
        if mode == "matched":
            assert part.all3.all()
        results.append(part)
    scores = pd.concat(results, ignore_index=True)
    aggregate = (
        scores.groupby("id")
        .agg(
            worst=("gap", "min"),
            passes=("all3", "sum"),
            median=("gap", "median"),
            lag=("relative", "min"),
            extra_risk=("delta_dd", "max"),
            win_diff=("delta_win", "min"),
        )
        .reset_index()
    )
    meta = pd.DataFrame(
        [
            {
                **formula(i),
                "changes": sum(a != b for a, b in zip(decode(i), D2, strict=True)),
            }
            for i in candidates
        ]
    )
    aggregate = aggregate.merge(meta, on="id")
    position = (
        aggregate[aggregate.worst >= aggregate.worst.max() - 1e-12]
        .sort_values(["changes", "id"])
        .iloc[0]
    )
    selected = int(position.id)
    group = []
    for (start, mode), x in scores.groupby(["start", "mode"]):
        group.append(
            dict(
                start=start,
                mode=mode,
                count=len(x),
                paths=x.path.nunique(),
                better=(x.relative > 1e-10).sum(),
                safer=(x.delta_dd < -EPS).sum(),
                win=(x.delta_win >= -EPS).sum(),
                all3=x.all3.sum(),
                improve=(x.gap > EPS).sum(),
                min_gain=x.gain.min(),
                median=x.gain.median(),
                max_gain=x.gain.max(),
                min_dd=x.dd.min(),
                max_dd=x.dd.max(),
                min_win=x.win.min(),
                max_win=x.win.max(),
            )
        )
    adjacent = Local().neighbors(selected)
    news = {i: lab.make(decode(i)) for i in adjacent}
    near = pd.concat(
        [measure(news, q, s, m, cache) for s, m in product((G, MAIN, R), SCENES)],
        ignore_index=True,
    )
    near = near.merge(pd.DataFrame([formula(i) for i in adjacent]), on="id")
    return dict(
        filters=scores,
        comparison=pd.DataFrame(group),
        shortlist=aggregate.sort_values(
            ["worst", "changes", "id"], ascending=[False, True, True]
        ),
        nearest=near.assign(center=near.id == selected),
    ), selected


def research():
    from research.regime_v4_20261219 import panel

    from .designs import Lab

    assert (
        hashlib.sha256(
            (HERE / "BENCHMARK_PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    p = panel.restore(False)
    lab = Lab.from_panel(p)
    q = {k: v for k, v in lab.fixed().items() if k in GROUP}
    ids = matched(lab, q)
    with (
        patch.object(minutes, "local", local_fast),
        patch.object(execution, "POLICIES", GROUP),
        patch.object(influence, "PRINCIPAL", GROUP),
    ):
        with minutes.supplement(p) as proof:
            result, i = scan(lab, q, ids, {})
            result["source"] = proof.coverage()
        q["Screen"] = lab.make(decode(i))
        print("三个起点均胜过 v4 的候选", i, decode(i), flush=True)
        years = []
        trades = []
        earlier = Lab.from_panel(panel.restore(True), True)
        for start in (20110101, 20170101, MAIN, G, R):
            item = earlier.make(decode(i)) if start == 20110101 else q["Screen"]
            for mode in ("matched", "direct"):
                f = daily(item, start, mode)
                years.extend(
                    dict(origin=start, mode=mode, **r) for r in split(f, "Screen")
                )
        for start, k in product((G, R, MAIN), GROUP):
            ft = daily(q[k], start)
            trades.append(ledger(q[k], ft, start).assign(start=start, tag=k))
        result["trades"] = pd.concat(trades, ignore_index=True)
        result["annual"] = pd.DataFrame(years)
        result.update(execution.run(p, q))
        result.update(edge.exposures(lab, q))
        result.update(influence.head(q, result["trades"]))
        result.update(influence.removals(q))
        for row in result["filters"].query("id==@i").itertuples():
            field = "depth" if row.mode == "five" else "stress"
            f = result[field]
            z = f[
                (f.tag == "Screen")
                & (f.start == row.start)
                & (f["scene" if field == "depth" else "mode"] == row.mode)
            ]
            np.testing.assert_allclose(
                [row.win, row.gain, row.dd],
                z[["win", "gain", "dd"]].iloc[0],
                atol=1e-10,
            )
        return result
