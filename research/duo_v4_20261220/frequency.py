"""前 N 个已结束交易日是否出现首名。穷举相邻窗口，按训练顺序校验。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product

import numpy as np
import pandas as pd
from numba import njit, prange

from research.d2w_v4_20261220 import multiple as family
from research.multi_v4_20261220 import engine

from . import allocation as al
from . import basis as b
from . import multiple
from . import portfolio as po
from . import rotation as rt
from . import surface as su

PIN = "e81e826d3a912686525480977ab02e0b201345b7969fae9a85b16e60ece5b29f"
SPAN = (*range(1, 21), 30, 40, 60)
SHIFT = (-0.25, -0.20, -0.10, 0.10, 0.20, 0.25)
FIELDS = tuple(product((*map(str, SPAN), "prior", "mature", "afterK"), SHIFT))
BASE = ("GK", "H_G50", "Kpair", "H_Kpair", "WK", "H_mix")


def generate(a, f):
    t = a.tape
    sources = {
        "all": t.code >= 0,
        "prior": a.meta.old.to_numpy(bool),
        "mature": a.meta.gate.to_numpy(bool),
        "afterK": a.meta.gate.to_numpy(bool) & ~t.skip,
    }
    data = {}
    for key, flags in sources.items():
        z = np.r_[0, flags.cumsum()]
        j = np.arange(len(flags))
        for n in SPAN if key == "all" else [5]:
            y = (z[j] - z[np.maximum(0, j - n)]) > 0
            data[str(n) if key == "all" else key] = np.where(y, 1.0, -1.0)
            for r in np.flatnonzero(t.code >= 0):
                assert bool(y[r]) == bool(flags[max(0, r - n) : r].any())
    np.testing.assert_array_equal(data["5"], f.freq5.to_numpy())
    return data


def matrix(values):
    return np.array([0.5 + step * values[name] for name, step in FIELDS])


@njit(cache=True, parallel=True)
def loop(x, y, w, ym):
    z = np.empty((len(w), 8))
    for i in prange(len(w)):
        z[i] = rt.evaluate(x, y, w[i], ym)
    return z


def search(a, f, q, opts):
    assert (
        sha256(
            (b.HERE / "FREQUENCY_PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    targets = matrix(generate(a, f))
    summary = []
    picks = []
    for window in b.WINDOWS:
        t, s = b.train(a.tape, window)
        start = int(t.day[s])
        n = len(t.day) - s
        w = np.ascontiguousarray(targets[:, s : len(t.day)])
        measured = []
        for mode in (*rt.MODES, "joint"):
            results = []
            for pair in rt.PAIRS:
                p = opts[pair]
                x, y, _ = al.getpaths(t, p, start, mode)
                rate = loop(x, y, w, t.day[s:] // 100)
                results.append(rate)
                if window in ("reg", "long", "recent"):
                    for i, (name, step) in enumerate(FIELDS):
                        score, gain, dd, win, trades, sr, vol, multi = rate[i]
                        summary.append(
                            dict(
                                window=window,
                                mode=mode,
                                pair=pair,
                                history=name,
                                step=step,
                                score=score,
                                gain=gain,
                                dd=dd,
                                win=win,
                                n=trades,
                                sharpe=sr,
                                vol=vol,
                                multi=multi,
                            )
                        )
            if mode in rt.MODES:
                ref = engine.sim(t, q["W"], start, mode, keep=False)
                baseline = rt.h.assess(
                    ref["sharpe"],
                    ref["mean"],
                    ref["downside"],
                    ref["trimmed"],
                    ref["vol"],
                    np.log1p(ref["gain"]) * 242 / n,
                    ref["dd"],
                    (0.5 * 10 + ref["win"] * ref["n"]) / (ref["n"] + 10),
                )
                v = np.stack(results)
                assert (v[:, :, 4] * 242 >= 8 * n).all()
                measured.append(v[:, :, 0] - baseline)
        scores = np.min(measured, axis=0) * 0.6 + np.mean(measured, axis=0) * 0.4
        for j, k in enumerate(rt.PAIRS):
            i = scores[j].argmax()
            picks.append(
                dict(
                    pair=k,
                    window=window,
                    history=FIELDS[i][0],
                    step=FIELDS[i][1],
                    score=scores[j, i],
                    sha=su.fingerprint(scores[j]),
                )
            )
    return dict(freq_all=pd.DataFrame(summary), freq_picks=pd.DataFrame(picks))


def extend(a, f, selection, series):
    raw = generate(a, f)
    features = f.copy()
    for name, v in raw.items():
        features["range_" + name] = v
    for k in BASE:
        way = -0.25 if k in ("Kpair", "H_Kpair") else 0.25
        series["F_" + k] = {0: (k, "freq5", 0.5, way)}
        by_window = {
            r.window: (k, "range_" + str(r.history), 0.5, r.step)
            for r in selection[selection.pair == k].itertuples()
        }
        series["F_walk_" + k] = {
            d: by_window[label] for label, d in b.EFFECTIVE.items()
        }
    return features


@njit(cache=True, parallel=True)
def quarter_grid(x, y, signal, ym):
    k = len(rt.C) * len(rt.LEVEL)
    z = np.zeros((len(signal) * k, 15))
    for i in prange(len(signal)):
        for j, c in enumerate(rt.C):
            for m, step in enumerate(rt.LEVEL):
                w = np.minimum(0.75, np.maximum(0.25, c + step * signal[i]))
                path, _ = po.assemble(x, y, w, True)
                prev = 1.0
                row = i * k + len(rt.LEVEL) * j + m
                for d in range(len(ym)):
                    if d == len(ym) - 1 or ym[d] != ym[d + 1]:
                        z[row, ym[d]] = np.log(path[d, 0] / prev)
                        prev = path[d, 0]
    return z


def corrected(a, original, opts, curves, allprev):
    t = a.tape
    lo = t.day.searchsorted(b.G)
    m = multiple.quarter(t.day[lo:])
    extra = np.array(list(generate(a, original).values()))
    mats = []
    for tag in rt.PAIRS:
        x, y, n = al.getpaths(t, opts[tag], b.G, "matched")
        signals = rt.signals(t, a.meta.S_cut.to_numpy(), original, lo, x, y)
        plan = np.vstack((signals, extra[:, lo:]))
        z = quarter_grid(x, y, plan, m - m[0])
        mats.append(z)
    allq = np.vstack((*mats, np.stack(list(curves.values()))))
    sig = family.signs(15)
    rows = []
    envelope = {}
    for ref in ("W", "Original", "K"):
        base = curves[ref]
        for norm in (False, True):
            label = ref + ("_norm" if norm else "_log")
            peaks = family.maxima(allq, base, norm)
            full = np.maximum(peaks, allprev[label].to_numpy())
            envelope[label] = full
            for tag, x in curves.items():
                if tag == ref:
                    continue
                v = multiple.normalize(x[None, :], base, norm)[0]
                z = sig @ v
                rows.append(
                    dict(
                        tag=tag,
                        reference=ref,
                        scaled=norm,
                        value=z[0],
                        quarters=int((x > base + 1.0e-10).sum()),
                        test=(z >= z[0] - 1.0e-10).mean(),
                        rotation=(peaks >= z[0] - 1.0e-10).mean(),
                        combined=(full >= z[0] - 1.0e-10).mean(),
                    )
                )
    return pd.DataFrame(rows), pd.DataFrame(envelope).rename_axis("sign").reset_index()
