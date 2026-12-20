"""已知信号密集程度、原排序及单仓时钟的独立诊断。"""

from __future__ import annotations
import numpy as np
import pandas as pd

from research.regime_v4_20261219.panel import restore
from . import challenge
from .config import HERE, filehash, STARTS, MODES
from .cohort import collect, HORIZON
from .feedback import peer_gains, feedback, signal
from .guarded import History, BASE
from .single import R25, strategies
from .exposure import stats, scale
from .balance import weighted

PIN = "73a38d3646ee30526e2535dec5d85fcd983b2b9495b200215f925cd1ec6fec6d"
LAGS = (1, 2, 3, 4, 5, 6, 8, 10, 15, 20)


def recalculate(p, t, j, lead, first):
    # 只读 T 日技术列，特征先转双精度。同分按代码的原顺序。先在原技术池内校验第一。
    v = p.f[t, j].astype(float)
    r, r5, body, loc, vol = v[:, [0, 2, 5, 6, 9]].T
    rho, g, g5, g20, breadth = v[:, [25, 28, 30, 32, 33]].T
    score = np.where(
        lead,
        2 * loc + np.minimum(4, vol) + 0.35 * body + 2 * rho + breadth + 0.2 * g,
        -r5 + 0.75 * r + loc + np.nan_to_num(g5) + 0.2 * np.nan_to_num(g20),
    )
    assert np.isfinite(score).all()
    index = np.full(len(p.days), -1, np.int32)
    nextbest = index.copy()
    ranks = np.zeros(len(t), int)
    audit = []
    for date in np.unique(t[first]):
        ii = np.flatnonzero(t == date)
        assert (np.diff(j[ii]) > 0).all()
        ix = ii[np.argsort(-score[ii], kind="stable")]
        assert first[ix[0]] and first[ix].sum() == 1
        ranks[ix] = np.arange(1, len(ix) + 1)
        index[date] = ix[0]
        if len(ix) > 1:
            nextbest[date] = ix[1]
        audit.append(
            dict(
                signal=p.days[date],
                code=p.codes[j[ix[0]]],
                leader=lead[ix[0]],
                n=len(ix),
                score=score[ix[0]],
                runner=p.codes[j[ix[1]]] if len(ix) > 1 else "",
                margin=score[ix[0]] - score[ix[1]] if len(ix) > 1 else np.nan,
            )
        )
    return index, nextbest, ranks, pd.DataFrame(audit)


def conditions(a):
    m = a.x.frame
    top = a.p[:, 0] != 0
    route = m.above20.to_numpy() >= 0.5
    market = np.where(
        route,
        (m.score >= 70) & (m["count"] >= 80),
        (m.advance > 0.5) & (m.market_vol > 1.10),
    )
    assert (market[top]).all()

    def seen(x, n):
        # 最近 n 个交易日均位于发单信号前。1 表示密集，-1 表示稀疏，0 表示资料不足。
        v = pd.Series(x).rolling(n).sum().shift().to_numpy()
        return np.where(np.isfinite(v), np.where(v > 0, 1, -1), 0)

    ans = {}
    for n in LAGS:
        ans["top", n] = seen(top, n)
        ans["market", n] = seen(market, n)
        ans["same", n] = np.where(route, seen(top & route, n), seen(top & ~route, n))
    return ans


def independent(a, p, t, j, lead, ranks, masks, starts):
    out = []
    valid = (ranks > 0) & (t + HORIZON < len(a.days))
    ii, jj, kk = t[valid], j[valid], ranks[valid]
    nxt = ii[:, None] + np.arange(1, HORIZON + 1)
    gains, _ = peer_gains(p.bars(nxt, jj[:, None]), lead[valid], a.days[nxt], 0)
    signal_days = ii[kk == 1]
    data = pd.DataFrame(dict(t=ii, rank=kk, g=gains))
    z = pd.DataFrame(index=signal_days)
    for k, cut in [
        ("top", kk == 1),
        ("second", kk == 2),
        ("three_five", (kk >= 3) & (kk <= 5)),
        ("six_ten", (kk >= 6) & (kk <= 10)),
        ("rest", kk > 10),
        ("other", kk > 1),
    ]:
        z[k] = data[cut].groupby("t").g.mean()
    z["spread"] = z.top - z.other
    z["branch"] = np.where(a.p[signal_days, 0] > 0, "A", "B")
    z["day"] = a.days[signal_days]
    z["finished"] = a.days[signal_days + HORIZON]
    for s in starts:
        issued = (
            a.frame(s, BASE).order.reindex(a.days, fill_value=0).to_numpy()[signal_days]
            == 1
        )
        pools = {"all": np.ones(len(z), bool), "issued": issued, "busy": ~issued}
        for (name, n), q in masks.items():
            for label, ok in pools.items():
                if label != "all" and (n != 5 or name != "top"):
                    continue
                for key, sub in (
                    ("all", np.ones(len(z), bool)),
                    ("A", z.branch == "A"),
                    ("B", z.branch == "B"),
                ):
                    if key != "all" and (n != 5 or name != "top"):
                        continue
                    for group in (0, -1, 1):
                        if group == 0 and (n != 5 or name != "top"):
                            continue
                        pick = ok & sub & (z.day >= s)
                        if group:
                            pick &= q[signal_days] == group
                        f = z[pick]
                        if len(f):
                            out.append(
                                dict(
                                    start=s,
                                    scene=label,
                                    branch=key,
                                    kind=name,
                                    lag=n,
                                    cluster=group,
                                    n=len(f),
                                    pairs=f.spread.count(),
                                    **f[
                                        [
                                            "top",
                                            "second",
                                            "three_five",
                                            "six_ten",
                                            "rest",
                                            "other",
                                            "spread",
                                        ]
                                    ]
                                    .mean()
                                    .to_dict(),
                                    top_median=f.top.median(),
                                    positive=(f.top > 1e-10).mean(),
                                )
                            )
    return z.reset_index(drop=True), out


def perturb(a, src, index, runner, starts):
    t, first, side, ids, mult, bars, _ = src
    np.testing.assert_array_equal(np.flatnonzero(index >= 0), t[first])
    assert (ids[runner[runner >= 0]] != 0).all()
    w = np.column_stack([scale(mult), scale(mult * 0.95)])
    enabled = signal(a.days, feedback(a)) > 0
    bundle = np.array([BASE, R25, BASE, R25], float)
    u = np.random.default_rng(835190).random((len(a.days), 512)).T
    out = []
    for s in starts:
        lo = int(a.days.searchsorted(s))
        for mode in ("matched", "open"):
            for rate in (0, 0.01, 0.05, 0.1, 0.25, 1.0):
                mask = (runner >= 0) & (u < rate)
                arr = np.where(mask, runner, index)
                if rate == 0 or rate == 1:
                    arr = arr[:1]
                y = challenge.runs(
                    a.days,
                    bars,
                    a.p,
                    a.cool,
                    a.calm,
                    np.ascontiguousarray(arr),
                    ids,
                    w,
                    enabled,
                    bundle,
                    lo,
                    MODES.index(mode),
                )
                if rate == 0:
                    orig = y[0].copy()
                    for tag, k in (("v4", 0), ("hybrid", 3)):
                        b, r, _ = strategies(a, s)[tag]
                        x = b.frame(s, r, mode)
                        np.testing.assert_allclose(
                            orig[k, :2],
                            [x.nav.iloc[-1], x.drawdown.max()],
                            rtol=1e-10,
                            atol=1e-10,
                        )
                for tag, k in (("v4", 0), ("hybrid", 3)):
                    target = y[:, k]
                    rel = target[:, 0] / orig[k, 0] - 1
                    ratio = target[:, 0] / y[:, 0, 0] - 1
                    out.append(
                        dict(
                            start=s,
                            mode=mode,
                            swap=rate,
                            tag=tag,
                            paths=len(y),
                            eligible=(runner[lo:] >= 0).sum(),
                            changed=np.mean(mask[:, lo:].sum(axis=1)),
                            **dict(zip(challenge.FIELDS, np.median(target, axis=0))),
                            against_original=np.median(rel),
                            p10=np.quantile(rel, 0.1),
                            p90=np.quantile(rel, 0.9),
                            beat_original=(rel > 1e-10).mean(),
                            against_paired=np.median(ratio),
                            beat_paired=(ratio > 1e-10).mean(),
                            dd_worse=(target[:, 1] - y[:, 0, 1] > 1e-10).mean(),
                        )
                    )
    return out


def scenarios(a, masks, starts):
    results = []
    choices = strategies(a, starts[0])
    for tag in ("v4", "hybrid"):
        _, r, w = choices[tag]
        for (kind, n), v in masks.items():
            dense = v > 0
            for option in ("plain", "shrink", "lean", "reverse", "skip", "bid"):
                if option == "plain" and (kind != "top" or n != 5):
                    continue
                if (kind != "top" or n != 5) and option not in (
                    "shrink",
                    "lean",
                    "reverse",
                ):
                    continue
                weights = w.copy()
                if option == "shrink":
                    weights[dense] *= 0.75
                if option in ("lean", "reverse"):
                    weights *= 1 + (-0.1 if option == "lean" else 0.1) * v
                b = weighted(a, scale(weights))
                if option == "skip":
                    b.p[dense, 0] = 0.0
                if option == "bid":
                    b.p[dense, 1] -= 50
                for s in starts:
                    for mode in ("matched", "open", "direct"):
                        x = b.frame(s, r, mode)
                        hit = x.order.to_numpy() > 0
                        count = (hit & dense[a.days.searchsorted(s) :]).sum()
                        if option == "plain":
                            np.testing.assert_allclose(
                                x.nav, choices[tag][0].frame(s, r, mode).nav, atol=1e-10
                            )
                        results.append(
                            dict(
                                start=s,
                                mode=mode,
                                tag=tag,
                                kind=kind,
                                lag=n,
                                method=option,
                                dense=int(count),
                                **stats(x),
                            )
                        )
    return results


def experiment(early):
    a = History(early)
    starts = STARTS[-1:] if early else STARTS[:-1]
    masks = conditions(a)
    p = restore(early)
    t, j, lead, gate, first = collect(p, a.x)
    t, j, lead, first = [v[gate] for v in (t, j, lead, first)]
    index, runner, ranks, audit = recalculate(p, t, j, lead, first)
    independent_data, summary = independent(a, p, t, j, lead, ranks, masks, starts)
    del p
    y = scenarios(a, masks, starts)
    v = perturb(a, challenge.universe(a, early), index, runner, starts)
    return (
        audit,
        independent_data,
        pd.DataFrame(summary),
        pd.DataFrame(y),
        pd.DataFrame(v),
    )


def evaluate():
    assert __debug__ and filehash(HERE / "CADENCE_PLAN.md") == PIN
    cols = zip(*(experiment(k) for k in (False, True)))
    return {
        k: pd.concat(v, ignore_index=True)
        for k, v in zip(("ranks", "outcomes", "groups", "cadence", "swaps"), cols)
    }


if __name__ == "__main__":
    for key, rows in evaluate().items():
        if (HERE / "challenge" / (key + ".csv")).read_text(
            "utf8"
        ) != challenge.canonical(rows):
            raise ValueError(f"信号间隔复算差异 {key}")
        print(key, len(rows), "复算一致")
