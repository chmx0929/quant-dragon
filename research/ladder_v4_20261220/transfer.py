"""数千个候选共享同一个日期环境。先按日聚合，严格延迟揭示；再以完整单仓作横向挑战。"""

from __future__ import annotations
import gc
import numpy as np
import pandas as pd
from numba import njit, prange
from research.auction_v4_20261219.cohort import collect, HORIZON
from research.auction_v4_20261219.breadth import all_atr
from research.auction_v4_20261219.exposure import scale
from research.auction_v4_20261219.guarded import EMPTY, march
from research.auction_v4_20261219.single import R25
from research.auction_v4_20261219.peers import values
from research.auction_v4_20261219.challenge import selected
from research.regime_v4_20261219.inputs import Quotes, QUOTES
from .signals import MAIN, G, R, B, S
from .focus import series, TARGETS

N = 1024
SEED = 17272026
TAGS = (S, B, "C", "K", "Q", "D", "P")


def populations(p, u):
    t, j, lead, old, first = collect(p, u.a.x)
    market = u.m
    gate = np.where(
        lead,
        (u.ratings["strength"][t] >= 70) & (market["count"].to_numpy()[t] >= 80),
        old,
    )
    forced = gate & first
    idx = np.flatnonzero((u.books["strength"].p[:, 0] != 0) & (u.days >= 20110101))
    np.testing.assert_array_equal(t[forced], idx)
    np.testing.assert_array_equal(
        p.codes[j[forced]], u.a.x.stocks[abs(u.books["strength"].p[idx, 0]).astype(int)]
    )
    return t, j, lead, old, gate, first


def opportunities(p, u, data):
    t, j, lead, old, gate, first = data
    mask = t + HORIZON < len(p.days)
    t, j, lead, old, gate, first = (f[mask] for f in data)
    ret = np.empty((len(t), 3))
    for i in range(0, len(t), 2048):
        s = slice(i, i + 2048)
        times = t[s, None] + np.arange(1, HORIZON + 1)
        quotes = p.bars(times, j[s, None])
        ret[s] = values(
            quotes,
            lead[s],
            np.zeros(len(t[s]), bool),
            u.a.calm[times],
            np.array([[0.0, 2.0]]),
        )[:, 0, :3]
    assert np.isfinite(ret).all()
    frame = pd.DataFrame(
        dict(
            t=t,
            signal=p.days[t],
            released=p.days[t + HORIZON],
            branch=np.where(lead, "lead", "breakout"),
            old=old,
            gate=gate,
            first=first,
            gain=ret[:, 0],
            filled=ret[:, 1],
            closed=ret[:, 2],
        )
    )
    grouped = (
        frame.groupby(["t", "signal", "released", "branch", "old", "gate", "first"])
        .agg(
            n=("gain", "size"),
            mean=("gain", "mean"),
            filled=("filled", "sum"),
            closed=("closed", "sum"),
        )
        .reset_index()
    )
    for k in ("K", "Q", "D"):
        grouped[k] = series(u, k)[grouped.t.to_numpy()]
    results = []
    for name in ("K", "Q", "D"):
        for start, stop in [(20170101, 20230101), (MAIN, G), (G, 0), (R, 0)]:
            subset = grouped[
                (grouped.gate)
                & (grouped.signal >= start)
                & (grouped.released < (stop or 20990101))
            ]
            for (first, branch, active), z in subset.groupby(["first", "branch", name]):
                results.append(
                    dict(
                        rule=name,
                        start=start,
                        stop=stop,
                        first=first,
                        branch=branch,
                        active=active,
                        days=len(z),
                        offers=z.n.sum(),
                        entered=z.filled.sum(),
                        closed=z.closed.sum(),
                        mean=z["mean"].mean(),
                        median=z["mean"].median(),
                        positive=z["mean"].gt(1e-11).sum(),
                    )
                )
    return grouped, pd.DataFrame(results)


def predictive(u, raw, span=0):
    """预测 T 收盘时仅按揭示日反查观察批次。未来结局不能决定过去的样本是否被纳入。"""
    df = raw[(~raw["first"]) & (raw.n >= 6)].sort_values("released")
    names = df.t.to_numpy()
    release = u.days.searchsorted(df.released)
    assert np.array_equal(release, names + HORIZON)
    y = np.clip(df["mean"].to_numpy(), -0.15, 0.15)
    side = u.m.above20.to_numpy() >= 0.5
    x = 2 * np.column_stack([u.tape.state(3, 120), u.tape.state(20, 240)]) - 1
    good = np.isfinite(x).all(axis=1)
    pred = np.full(len(u.days), np.nan)
    audit = []
    for t in range(len(u.days)):
        if not good[t]:
            continue
        start = 0 if not span else max(0, t + 1 - span)
        rows = np.flatnonzero(
            (release <= t) & (release >= start) & (side[names] == side[t]) & good[names]
        )
        if len(rows) < 60:
            continue
        loc = names[rows]
        assert loc.max() + HORIZON <= t
        xx = x[loc]
        avg = xx.mean(axis=0)
        centered = xx - avg
        z = y[rows]
        coef = np.linalg.solve(
            centered.T @ centered + 20 * np.eye(x.shape[1]), centered.T @ (z - z.mean())
        )
        pred[t] = (x[t] - avg) @ coef + z.mean()
        audit.append(
            dict(
                span=span,
                day=u.days[t],
                n=len(rows),
                last=u.days[loc.max()],
                released=u.days[release[rows].max()],
                mu=z.mean(),
                prediction=pred[t],
                eligible=bool(u.books["strength"].p[t, 0]),
                reduce=bool(pred[t] < 0),
            )
        )
    return pred, pd.DataFrame(audit)


def learn(p, u):
    data = populations(p, u)
    groups, summary = opportunities(p, u, data)
    out = {}
    records = []
    for k, span in [("ridge_history", 0), ("ridge_two", 504)]:
        v, table = predictive(u, groups, span)
        out[k] = u.make("strength", keep=50, custom=v < 0)
        for date in (20221231, 20240430, 20251231, 20260511):
            short, _ = predictive(u, groups[groups.released <= date], span)
            np.testing.assert_allclose(
                v[u.days <= date],
                short[u.days <= date],
                rtol=1e-12,
                atol=1e-12,
                equal_nan=True,
            )
        records.append(table)
    f = pd.concat(records, ignore_index=True)
    assert f.released.le(f.day).all()
    return out, dict(training_days=groups, related=summary, predictions=f), data


@njit(cache=True, parallel=True)
def simulations(
    days, price, base, cool, calm, action, signals, limits, ix, ids, k, rule, lo, mode
):
    result = np.empty((len(ix), len(action), 4))
    for i in prange(len(ix)):
        plan = base.copy()
        for case in range(len(action)):
            for a in range(lo, len(days)):
                target = ix[i, a]
                plan[a, 0] = 0
                plan[a, 9] = 0
                if target < 0 or not action[case, a]:
                    continue
                if limits[case] == 0 and signals[case, a]:
                    continue
                plan[a, 0] = ids[target]
                v = k[target]
                if signals[case, a] and limits[case] > 0:
                    v = (
                        np.rint(
                            2500.0
                            * v
                            * (1.0 - (1.0 - limits[case] / 100) * signals[case, a])
                        )
                        / 2500.0
                    )
                plan[a, 5] = 0.5 * v
                plan[a, 6] = 0.25 * v
            f = march(days, price, plan, cool, calm, lo, len(days), rule, mode, EMPTY)
            result[i, case, 0] = f[-1, 0]
            result[i, case, 1] = np.max(f[:, 2])
            result[i, case, 2] = f[:, 4].sum() / max(1.0, f[:, 3].sum())
            result[i, case, 3] = f[:, 3].sum()
    return result


def transfer(p, u, data, primary):
    t, j, lead, old, gate, first = data
    relevant = (old | gate) & (u.days[t] >= G)
    t, j, lead, old, gate, first = [f[relevant] for f in data]
    valid = np.zeros((len(TAGS), len(u.days)), bool)
    risk = np.array([series(u, name) for name in TAGS], float)
    keep = np.array([TARGETS[name][2] for name in TAGS])
    for i, k in enumerate(TAGS):
        valid[i, t] = old if k in (S, B) else gate
    atr = all_atr(p, t, j)
    size = scale(
        1.0
        + 0.5 * (np.clip(np.where(np.isfinite(atr), atr / 4.0, 1.0), 0.5, 1.5) - 1.0)
    )
    ids = np.where(lead, 1, -1) * np.arange(1, len(j) + 1)
    assets, bpos = np.unique(j, return_inverse=True)
    # 保留所有日历和完整成交历史。证券列的排列不作为任何信号。
    raw = np.zeros((len(p.days), len(assets), len(QUOTES)))
    for i in range(int(np.searchsorted(u.days, G)), len(u.days), 16):
        times = np.arange(i, min(len(p.days), i + 16))
        raw[times] = p.bars(times[:, None], assets[None, :])
    quotes = Quotes(
        raw,
        np.vstack([[-1, -1], np.column_stack([t, bpos.ravel()])]).astype(np.int32),
        u.days,
    )
    cases = []
    summary = []
    for real in (True, False):
        sample = selected(1 if real else N, u.days, t, first if real else ~first, SEED)
        cut = u.days.searchsorted(20250101)
        check = selected(
            1 if real else N,
            u.days[:cut],
            t,
            (first if real else ~first) & (t < cut),
            SEED,
        )
        np.testing.assert_array_equal(sample[:, :cut], check)
        for start in (G, R):
            for mode, code in (("matched", 0), ("direct", 2)):
                if start == R and code:
                    continue
                y = simulations(
                    u.days,
                    quotes,
                    u.a.p,
                    u.a.cool,
                    u.a.calm,
                    valid,
                    risk,
                    keep,
                    sample,
                    ids,
                    size,
                    np.array(R25),
                    u.days.searchsorted(start),
                    code,
                )
                assert np.isfinite(y).all()
                if real:
                    for i, k in enumerate(TAGS):
                        v, rule, _ = primary[k][1]
                        f = v.run(start, rule, mode)
                        np.testing.assert_allclose(
                            y[0, i],
                            [
                                f[-1, 0],
                                max(f[:, 2]),
                                f[:, 4].sum() / f[:, 3].sum(),
                                f[:, 3].sum(),
                            ],
                            atol=1e-10,
                            rtol=1e-10,
                        )
                    continue
                for i, k in enumerate(TAGS):
                    z = y[:, i]
                    cases.append(
                        pd.DataFrame(
                            dict(
                                tag=k,
                                start=start,
                                mode=mode,
                                trial=np.arange(N),
                                gain=z[:, 0] - 1,
                                dd=z[:, 1],
                                win=z[:, 2],
                                n=z[:, 3],
                            )
                        )
                    )
                    for ref in (S, "C"):
                        if k == ref:
                            continue
                        b = y[:, TAGS.index(ref)]
                        diff = z[:, 0] / b[:, 0] - 1
                        more = diff > 1e-10
                        lower = z[:, 1] < b[:, 1] - 1e-10
                        summary.append(
                            dict(
                                tag=k,
                                start=start,
                                mode=mode,
                                base=ref,
                                n=N,
                                gain=np.median(z[:, 0] - 1),
                                dd=np.median(z[:, 1]),
                                win=np.median(z[:, 2]),
                                trades=np.median(z[:, 3]),
                                more=more.sum(),
                                safer=lower.sum(),
                                both=(more & lower).sum(),
                                mean_relative=diff.mean(),
                                mid=np.median(diff),
                                q05=np.quantile(diff, 0.05),
                                q95=np.quantile(diff, 0.95),
                            )
                        )
    del raw, quotes
    gc.collect()
    return dict(
        transfer=pd.DataFrame(summary),
        other_accounts=pd.concat(cases, ignore_index=True),
    )
