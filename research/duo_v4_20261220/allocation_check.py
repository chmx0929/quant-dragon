"""逐日解释实际转账和份额。中断后重新计算当晚两侧的即时资格，不能锁定原路径。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
from numba import njit, prange

from research.multi_v4_20261220 import engine, metrics, timing
from research.multi_v4_20261220.rules import SCENES

from . import allocation, failures, traces
from . import basis as b
from . import portfolio as po
from . import rotation as rt

WATCH = (
    "R_absolute",
    "R_diverse",
    "R_increment",
    "R_fixed",
    "R_span",
    "R_walk_fixed",
    "R_walk_absolute",
    "R_walk_increment",
    "R_walk_gain",
    "R_GK_shrink",
    "R_GK_boost",
    "R_H_mix_shrink",
    "F_GK",
    "F_Kpair",
    "F_WK",
    "F_H_mix",
    "F_walk_GK",
    "F_walk_H_G50",
    "F_walk_H_mix",
    "F_walk_Kpair",
    "F_walk_H_Kpair",
    "Four_GK",
    "Four_H_G50",
    "Four_Kpair",
    "Four_H_Kpair",
)
REFS = (
    "v4",
    "W",
    "K",
    "GK",
    "Original",
    "Kpair",
    "H_Kpair",
    "H_G50",
    "K15W",
    "WK",
    "H_mix",
)


def proof(a, f, opts, series, start, mode):
    t = a.tape
    p = rt.describe(opts, series)
    g, z, c = rt.view(a, f, opts, series, start, mode)
    e = traces.proof(a, (p.left, p.right), start, mode)
    assert e.clashes == c
    x, y = [part.path for part in e.parts]
    goals = {}
    for i, d in enumerate(g.index):
        k = t.day.searchsorted(d)
        label, field, center, slope = series[max(v for v in series if v <= d)]
        if field == "exclusive":
            u = x.orders.iloc[i] - y.orders.iloc[i]
        elif field == "risk_delta":
            u = (x.fraction.iloc[i] - y.fraction.iloc[i]) / 0.625
        elif field == "fixed":
            u = 0.0
        elif field in ("calm", "skip", "weak", "board"):
            live = a.meta.S_cut.iloc[k] if field == "board" else getattr(t, field)[k]
            u = 1.0 if live else -1.0
        elif field.startswith("range_") or field == "freq5":
            name = field.removeprefix("range_") if field != "freq5" else "5"
            n = int(name) if name.isdigit() else 5
            span = slice(max(0, k - n), k)
            if name == "prior":
                eligible = a.meta.old.to_numpy()[span]
            elif name == "mature":
                eligible = a.meta.gate.to_numpy()[span]
            elif name == "afterK":
                eligible = a.meta.gate.to_numpy()[span] & ~t.skip[span]
            else:
                eligible = t.code[span] >= 0
            u = 1.0 if eligible.any() else -1.0
        else:
            u = f.at[d, field]
        target = np.clip(center + slope * u, 0.25, 0.75)
        if i == 0 or (not g.held.iloc[i] and g.orders.iloc[i]):
            goals[d] = target
        assert abs(g.target.iloc[i] - target) < 1e-10
    obj = SimpleNamespace(share=goals, policy="fixed", reset=True)
    merged = traces.merge(e, g, obj)
    return g, e, merged


def decomposition(a, q, opts):
    rows = []
    for tag in (
        *rt.PAIRS,
        "W25",
        "G30",
        "H_G30",
        "H_G40",
        "H_WKs",
        "size_peak_score",
        "wide_balanced",
        "balanced",
        "peak_sr",
        "H_reg_sharpe",
        "H_minimum_funded",
    ):
        p = opts[tag]
        for start in (b.G, b.MAIN, b.R):
            for mode in (
                ("matched", "direct", "joint", "late", "five")
                if start == b.G
                else ("matched",)
            ):
                x, y, c = allocation.getpaths(a.tape, p, start, mode)
                r0 = engine.sim(a.tape, p.left, start, mode, keep=False)
                r1 = engine.sim(a.tape, p.right, start, mode, keep=False)
                assert not c
                np.testing.assert_allclose(
                    [r0["gain"], r1["gain"]], [x[-1, 0] - 1, y[-1, 0] - 1], atol=1e-10
                )
                left = x[-1, 0]
                right = y[-1, 0]
                for share in sorted({float(p.share), 0.5}):
                    w = np.full(len(x), share)
                    drift = po.assemble(x, y, w, False, False)[1]
                    reset = po.assemble(x, y, w, True, False)[1]
                    np.testing.assert_allclose(
                        1 + drift[0], share * left + (1.0 - share) * right, atol=1e-10
                    )
                    premium = (
                        np.log1p(reset[0])
                        - share * np.log(left)
                        - (1 - share) * np.log(right)
                    )
                    assert premium >= -1.0e-10
                    rows.append(
                        dict(
                            tag=tag,
                            origin=start,
                            mode=mode,
                            share=share,
                            left=left - 1,
                            right=right - 1,
                            ldd=r0["dd"],
                            rdd=r1["dd"],
                            lsr=r0["sharpe"],
                            rsr=r1["sharpe"],
                            drift=drift[0],
                            gain=reset[0],
                            dd=reset[1],
                            sharpe=reset[6],
                            premium=premium,
                            change=reset[0] - drift[0],
                            beat=1 + reset[0] - max(left, right),
                            extra_sr=reset[6] - max(r0["sharpe"], r1["sharpe"]),
                        )
                    )
    return pd.DataFrame(rows)


def switches(a, f, series, start):
    lo = a.tape.day.searchsorted(start)
    n = len(a.tape.day) - lo
    t = a.tape
    null = np.zeros((n, 10))
    preset = rt.targets(t, f, a.meta.S_cut.to_numpy(), lo, null, null, series)
    z = np.zeros((n, 4))
    z[:, 0] = preset
    for d, row in sorted(series.items()):
        name, field, center, step = row
        z[t.day[lo:] >= d, 1:] = [
            1 if field == "exclusive" else 2 if field == "risk_delta" else 0,
            center,
            step,
        ]
    return z


@njit(cache=True)
def adjust(w, x, y):
    v = w[:, 0].copy()
    for j in range(len(x)):
        flag = w[j, 1]
        if flag > 0:
            live = (x[j, 6] - y[j, 6]) if flag == 1 else (x[j, 9] - y[j, 9]) / 0.625
            v[j] = max(0.25, min(0.75, w[j, 2] + w[j, 3] * live))
    return v


@njit(cache=True, parallel=True)
def stress(t, bl, lx, br, rx, lo, mode, shock, w):
    result = np.empty((len(shock), 7))
    for i in prange(len(shock)):
        x, y, _ = po.independent(
            t, bl, lx, br, rx, lo, len(t.day), mode, shock[i], shock[i]
        )
        z = po.assemble(x, y, adjust(w, x, y), True, False)[1]
        for j, h0 in enumerate((0, 1, 5, 6, 7, 3, 2)):
            result[i, j] = z[h0]
    return result


def scenario(a, f, opts, series, events, mode="matched"):
    t = a.tape
    lo = t.day.searchsorted(b.G)
    p = rt.describe(opts, series)
    w = switches(a, f, series, b.G)
    return stress(t, *po.clocks(t, p), lo, SCENES.index(mode), events, w)


def truncate(a, f, opts, series):
    t = a.tape
    lo = t.day.searchsorted(b.G)
    p = rt.describe(opts, series)
    x, y, c = allocation.getpaths(t, p, b.G, "matched")
    w = switches(a, f, series, b.G)
    z = po.assemble(x, y, adjust(w, x, y), True)[0]
    for end in range(lo + 1, len(t.day) + 1):
        limited = timing.short(t, end)
        u, v, _ = allocation.getpaths(limited, p, b.G, "matched")
        live = adjust(w[: end - lo], u, v)
        new = po.assemble(u, v, live, True)[0]
        assert np.array_equal(z[: len(new)], new)
    return len(x)


def tests(a, f, q, opts, strategies, trades):
    t = a.tape
    outputs = []
    decomposition = []
    stop = []
    losses = []
    for kind, events, dates in failures.opportunity(t, "matched"):
        if kind not in ("buy", "two", "miss5", "miss10", "block5", "normal"):
            continue
        for tag in WATCH:
            s = strategies[tag]
            z = scenario(a, f, opts, s, events)
            worst = z[:, 1].argmax()
            outputs.append(
                dict(
                    first=t.day[dates[worst, 0]] if dates[worst, 0] else 0,
                    second=t.day[dates[worst, 1]] if dates[worst, 1] else 0,
                    **failures.quant(tag, "matched", kind, z),
                )
            )
            if kind in ("normal", "two", "miss5"):
                g, _, _ = rt.view(a, f, opts, s, event=events[worst])
                r = metrics.measure(g)
                np.testing.assert_allclose(
                    z[worst], [r[k] for k in failures.FIELDS], atol=1e-10
                )
    for tag in WATCH:
        series = strategies[tag]
        own = trades[trades.tag == tag]
        stop.append(dict(tag=tag, dates=truncate(a, f, opts, series), max_diff=0.0))
        focus = [("base", 0, [])]
        for n in (1, 2, 3, 5):
            focus.extend(
                (k, n, v.nlargest(n, "log").buy.to_list())
                for k, v in (("self", own), ("Wtop", trades[trades.tag == "W"]))
            )
        for ref in REFS:
            delta = failures.contribution(trades, tag, ref)
            decomposition.append(delta.assign(tag=tag, reference=ref))
            for n in (1, 2, 3, 5):
                days = delta[delta["diff"] > 1e-11].head(n).buy.to_list()
                if days:
                    focus.append((ref, n, days))
        e = np.zeros((len(focus), len(t.day), 2), np.int8)
        for i, (_, _, days) in enumerate(focus):
            if days:
                e[i, t.day.searchsorted(days), 0] = -1
        z = scenario(a, f, opts, series, e)
        for ref in REFS:
            # 标准删除以两种方案同日执行。相对增量删除也以两侧同一天拒买。
            selected = [
                j
                for j, (k, n, _) in enumerate(focus)
                if k in ("base", "Wtop", "self", ref)
            ]
            v = failures.scenario(a, q, opts, ref, e[selected])
            for j, h0 in enumerate(selected):
                kind, n, days = focus[h0]
                losses.append(
                    dict(
                        tag=tag,
                        reference=ref,
                        kind=kind,
                        n_drop=n,
                        dates=" ".join(map(str, days)),
                        gain=z[h0, 0],
                        other=v[j, 0],
                        dd=z[h0, 1],
                        other_dd=v[j, 1],
                        sr=z[h0, 3],
                        other_sr=v[j, 3],
                    )
                )
    return dict(
        rot_fail=pd.DataFrame(outputs),
        rot_sources=pd.concat(decomposition, ignore_index=True),
        rot_prefix=pd.DataFrame(stop),
        rot_remove=pd.DataFrame(losses),
    )
