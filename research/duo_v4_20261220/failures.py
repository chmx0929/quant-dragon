"""按真实买卖顺序重播拒买、晨核失败与延卖。移除日期与赢家只用于事后反证。"""

from __future__ import annotations

from itertools import combinations

import numpy as np
import pandas as pd
from numba import njit, prange

from research.multi_v4_20261220 import engine, metrics, paired
from research.multi_v4_20261220.rules import SCENES

from . import basis as b
from . import catalog as cat
from . import portfolio as po
from . import reports, surface

FIELDS = ("gain", "dd", "vol", "sharpe", "mean_gross", "n", "win")
TRIAL = (
    *cat.CORE,
    "primary_funded",
    "primary_pressure_all",
    "size_peak_gain",
    "sep_deep",
    "K30W",
    "WG",
)
PAIR_REF = ("W", "K", "Original", "GK")
FIXED = (
    "v4",
    "Original",
    "W",
    "K",
    "GK",
    "WK",
    "W25",
    "G30",
    "Kpair",
    "size_peak_score",
    "peak_sr",
)
SEED = 20261220123


@njit(cache=True, parallel=True)
def simulate(
    t, kind, left, lx, right, rx, lo, mode, events, arm, share, reset, method, window
):
    n = len(t.day)
    result = np.zeros((len(events), 7))
    blank = np.zeros((n, 2), np.int8)
    for i in prange(len(events)):
        if kind == 0:
            raw = engine.walk(t, left, lx, lo, n, mode, events[i], 0)[0]
            for j, k in enumerate((1, 2, 5, 6, 8, 4, 3)):
                result[i, j] = raw[k]
        elif kind == 1:
            # 只有旧版原均衡允许补充仓。该批量算法只汇出两侧净值，不把分拆交易计入胜率。
            old = paired.fast(t, left, lx, right, rx, lo, n, mode, events[i])
            for j in range(5):
                result[i, j] = old[j]
            result[i, 5:] = np.nan
        else:
            x, y, _ = po.independent(
                t,
                left,
                lx,
                right,
                rx,
                lo,
                n,
                mode,
                events[i] if arm != 1 else blank,
                events[i] if arm != 0 else blank,
            )
            targets = po.adjust(x, y, share, method, window)
            _, z = po.assemble(x, y, targets, reset, False)
            for j, k in enumerate((0, 1, 5, 6, 7, 3, 2)):
                result[i, j] = z[k]
    return result


def scenario(a, q, opts, tag, events, mode="matched", arm=-1, start=b.G):
    t = a.tape
    lo = t.day.searchsorted(start)
    sides = cat.parts(tag, q, opts)
    x = engine.clock(t, sides[0])
    y = engine.clock(t, sides[-1])
    kind = 0 if len(sides) == 1 else 1 if tag == "Original" else 2
    assert arm == -1 or kind == 2
    p = opts.get(tag)
    args = (
        (po.mandate(t.day[lo:], p), p.reset, *po.param(p))
        if p
        else (np.array([0.5]), True, 0, 0)
    )
    z = simulate(t, kind, *x, *y, lo, SCENES.index(mode), events, arm, *args)
    assert np.isfinite(z[:, :5]).all()
    return z


def calendar(t, start=b.G):
    valid = np.flatnonzero((t.day >= start) & (t.code >= 0))
    ix = valid[valid + 1 < len(t.day)] + 1
    return ix


def quant(tag, mode, label, z):
    data = dict(
        tag=tag,
        mode=mode,
        kind=label,
        trials=len(z),
        checksum=surface.fingerprint(z[:, :5]),
    )
    for j, k in enumerate(FIELDS):
        if not np.isfinite(z[:, j]).all():
            continue
        row = np.quantile(z[:, j], [0, 0.05, 0.5, 0.95, 1])
        for stat, v in zip(("min", "p05", "median", "p95", "max"), row, strict=True):
            data[k + "_" + stat] = v
    return data


def verify(a, q, opts, tag, s, mode, values):
    g, _ = reports.view(a, q, opts, tag, b.G, mode, s)
    v = metrics.measure(g)
    m = 5 if tag == "Original" else len(FIELDS)
    np.testing.assert_allclose(
        [v[k] for k in FIELDS[:m]], values[:m], atol=1e-10, rtol=1e-10
    )
    return [v[k] for k in FIELDS]


def write_case(tag, mode, kind, v, **x):
    return dict(tag=tag, mode=mode, kind=kind, **x, **dict(zip(FIELDS, v, strict=True)))


def opportunity(t, mode):
    ix = calendar(t)
    pairs = np.asarray(list(combinations(ix, 2)), dtype=int)
    first = t.day.searchsorted(b.G)
    n = len(t.day) - first

    def blank(m):
        return np.zeros((m, len(t.day), 2), np.int8)

    yield "normal", blank(1), np.zeros((1, 2), int)
    if mode == "matched":
        for k in ("buy", "sell", "both", "block3", "block5", "block10"):
            dates = ix if k == "buy" else np.arange(first, len(t.day))
            e = blank(len(dates))
            if k in ("buy", "sell"):
                e[np.arange(len(e)), dates, int(k == "sell")] = -1
            else:
                width = int(k[5:]) if k != "both" else 1
                for i, day in enumerate(dates):
                    e[i, day : day + width, :] = -1
            yield k, e, np.column_stack([dates, dates])
        e = blank(len(pairs))
        for j in range(2):
            e[np.arange(len(e)), pairs[:, j], 0] = -1
        yield "two", e, pairs
    rng = np.random.default_rng(SEED)
    draw = rng.random((4096, n))
    for r in (5, 10):
        e = blank(len(draw))
        e[:, first:, :] = -np.int8((draw < r / 100)[:, :, None])
        yield f"miss{r}", e, np.zeros((len(e), 2), int)


def contests(t, trials, d, kind, mode, base, z, ref, w, out):
    idx = np.ones(len(z), bool)
    if kind in ("two", "buy"):
        # 包含跨两种账户的基础成交，去掉两者都无成交的无效日期。全体日期仍保留极值。
        idx = np.isin(t.day[trials], np.r_[d[base], d[ref]]).all(axis=1)
    better = z[:, 0] - w[:, 0]
    sr = z[:, 3] - w[:, 3]
    draw = w[:, 1] - z[:, 1]
    lo = idx.nonzero()[0][np.argmin(better[idx])]

    def fraction(v):
        return (v[idx] > 1e-10).mean()

    out.append(
        dict(
            tag=base,
            reference=ref,
            mode=mode,
            kind=kind,
            n=int(idx.sum()),
            better=fraction(better),
            risk=fraction(sr),
            lower=fraction(draw),
            both=float(((better[idx] > 1e-10) & (draw[idx] > 1.0e-10)).mean()),
            d05=np.quantile(better[idx], 0.05),
            median=np.median(better[idx]),
            d95=np.quantile(better[idx], 0.95),
            worst=better[lo],
            first=int(t.day[trials[lo, 0]]) if trials[lo, 0] else 0,
            second=int(t.day[trials[lo, 1]]) if trials[lo, 1] else 0,
            index=int(lo),
        )
    )


def outages(a, q, opts, trades):
    summaries = []
    compare = []
    samples = []
    singles = []
    arms = []
    t = a.tape
    active = {tag: g.buy.to_numpy() for tag, g in trades.groupby("tag")}
    for mode in ("matched", "joint"):
        for kind, e, dates in opportunity(t, mode):
            results = {}
            for tag in TRIAL:
                z = scenario(a, q, opts, tag, e, mode)
                results[tag] = z
                summaries.append(quant(tag, mode, kind, z))
                if kind == "normal":
                    verify(a, q, opts, tag, e[0], mode, z[0])
                if kind == "buy":
                    singles.append(
                        pd.DataFrame(z, columns=FIELDS).assign(
                            tag=tag, day=t.day[dates[:, 0]]
                        )
                    )
                if kind in ("buy", "two", "both", "sell", "block5", "miss5"):
                    for j, stat in ((0, "gain"), (1, "dd"), (3, "sharpe")):
                        i = int(z[:, j].argmax() if j == 1 else z[:, j].argmin())
                        x, y = dates[i]
                        samples.append(
                            write_case(
                                tag,
                                mode,
                                kind,
                                z[i],
                                first=int(t.day[x]) if x else 0,
                                second=int(t.day[y]) if y else 0,
                                criterion=stat,
                                index=i,
                            )
                        )
                        if tag in FIXED and j == 0 and kind in ("miss5", "two"):
                            verify(a, q, opts, tag, e[i], mode, z[i])
                if kind in ("buy", "miss5") and tag in opts and tag in cat.CORE:
                    for k in (0, 1):
                        v = scenario(a, q, opts, tag, e, mode, k)
                        arms.append(dict(arm=k, **quant(tag, mode, kind, v)))
            for tag in TRIAL:
                for ref in PAIR_REF:
                    if tag != ref:
                        contests(
                            t,
                            dates,
                            active,
                            kind,
                            mode,
                            tag,
                            results[tag],
                            ref,
                            results[ref],
                            compare,
                        )
            print("拒单", mode, kind, len(e), flush=True)
    return dict(
        faults=pd.DataFrame(summaries),
        common=pd.DataFrame(compare),
        fault_worst=pd.DataFrame(samples),
        fault_once=pd.concat(singles, ignore_index=True),
        one_arm=pd.DataFrame(arms),
    )


def important(t, own, ref):
    ix = calendar(t)
    assets = t.code[ix - 1]
    for n in (1, 2, 3, 5, 10):
        for kind, big in (("own", own), ("W", ref)):
            top = big.nlargest(n, "log")
            yield kind, n, t.day.searchsorted(top.buy.to_numpy())
            if n <= 5:
                codes = t.code[t.day.searchsorted(top.buy.to_numpy()) - 1]
                yield kind + "Names", n, ix[np.isin(assets, codes)]


def contribution(trades, k, ref):
    p = trades[trades.tag == k]
    v = trades[trades.tag == ref]
    col = ["buy", "symbol", "name"]
    z = (
        p[col + ["log"]]
        .merge(v[col + ["log"]], on=col, how="outer", validate="1:1")
        .fillna(0.0)
    )
    z["diff"] = z.log_x - z.log_y
    np.testing.assert_allclose(z["diff"].sum(), p.log.sum() - v.log.sum(), atol=1e-10)
    return z.sort_values(["diff", "buy"], ascending=[False, True])


def dependence(a, q, opts, trades):
    t = a.tape
    ref = trades[trades.tag == "W"]
    summaries = []
    gaps = []
    attribution = []
    for tag in TRIAL:
        v = trades[trades.tag == tag]
        sets = [("base", 0, np.empty(0, int)), *important(t, v, ref)]
        for label in ("W", "K", "Original", "GK", "WK", "K15W"):
            if label == tag:
                continue
            diff = contribution(trades, tag, label)
            attribution.append(diff.assign(tag=tag, reference=label))
            for n in (1, 2, 3, 5):
                focus = diff.loc[diff["diff"] > 1e-10].head(n)
                if len(focus):
                    sets.append(
                        ("vs" + label, n, t.day.searchsorted(focus.buy.to_numpy()))
                    )
        e = np.zeros((len(sets), len(t.day), 2), np.int8)
        for i, (_, _, dates) in enumerate(sets):
            e[i, dates, 0] = -1
        for mode in ("matched", "joint"):
            z = scenario(a, q, opts, tag, e, mode)
            for i, (kind, n, ix) in enumerate(sets):
                dates = " ".join(map(str, t.day[ix]))
                if kind.startswith("vs"):
                    continue
                r = z[i]
                if tag == "Original":
                    r = verify(a, q, opts, tag, e[i], mode, r)
                summaries.append(write_case(tag, mode, kind, r, n_drop=n, dates=dates))
            for label in ("W", "K", "Original", "GK", "WK", "K15W"):
                if tag == label:
                    continue
                indices = [
                    i
                    for i, (kind, n, _) in enumerate(sets)
                    if kind == "vs" + label or kind in ("base", "W", "WNames")
                ]
                y = scenario(a, q, opts, label, e[indices], mode)
                for j, i in enumerate(indices):
                    kind, n, ix = sets[i]
                    gaps.append(
                        dict(
                            tag=tag,
                            reference=label,
                            mode=mode,
                            kind=kind,
                            n_drop=n,
                            dates=" ".join(map(str, t.day[ix])),
                            gain=z[i, 0],
                            ref_gain=y[j, 0],
                            dd=z[i, 1],
                            ref_dd=y[j, 1],
                            sharpe=z[i, 3],
                            ref_sharpe=y[j, 3],
                        )
                    )
    return dict(
        remove=pd.DataFrame(summaries),
        gap=pd.DataFrame(gaps),
        sources=pd.concat(attribution, ignore_index=True),
    )
