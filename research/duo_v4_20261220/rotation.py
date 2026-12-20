"""在双方空仓时按当晚可见的一个指标分配两侧本金。只用两侧各自的开单标志，不能用明早成交。"""

from __future__ import annotations

from hashlib import sha256

import numpy as np
import pandas as pd
from numba import njit, prange

from research.multi_v4_20261220 import engine
from research.multi_v4_20261220.rules import SCENES

from . import allocation as al
from . import basis as b
from . import kernel as h
from . import portfolio as po
from . import surface as su

PIN = "35ee3add21f2cf26a774c3427b096b614fc336d61d3c19c9b34bc15de285b096"
PAIRS = (
    "WK",
    "GK",
    "Kpair",
    "WG",
    "G_K30W",
    "G_K15W",
    "H_G50",
    "H_mix",
    "H_GW30",
    "H_Kpair",
)
LOGIC = ("exclusive", "risk_delta", "calm", "skip", "weak", "board")
C = (0.3, 0.4, 0.5, 0.6, 0.7)
LEVEL = (-0.3, -0.25, -0.2, -0.1, 0.0, 0.1, 0.2, 0.25, 0.3)
MODES = (*b.MODES, "late")


def signals(t, high, f, lo, x, y):
    idx = np.arange(lo, lo + len(x))
    np.testing.assert_array_equal(t.day[idx], f.index.to_numpy()[idx])
    state = np.vstack(
        [
            x[:, 6] - y[:, 6],
            (x[:, 9] - y[:, 9]) / 0.625,
            np.where(t.calm[idx], 1.0, -1.0),
            np.where(t.skip[idx], 1.0, -1.0),
            np.where(t.weak[idx], 1.0, -1.0),
            np.where(high[idx], 1.0, -1.0),
            f.to_numpy()[idx].T,
        ]
    )
    assert np.isfinite(state).all() and np.abs(state).max() <= 1.0 + 1.0e-11
    return np.ascontiguousarray(state)


@njit(cache=True)
def evaluate(x, y, target, ym):
    z, m = po.assemble(x, y, target, True)
    n = len(x)
    a = c = 0.0
    base = prev = 1.0
    sq = mu = 0.0
    for i in range(n):
        change = z[i, 0] / prev - 1.0
        mu += change
        sq += min(change, 0.0) ** 2
        prev = z[i, 0]
        if i + 1 == n or ym[i] != ym[i + 1]:
            g = np.log(prev / base)
            if g > a:
                a, c = g, a
            elif g > c:
                c = g
            base = prev
    score = h.assess(
        m[6],
        mu * 242 / n,
        np.sqrt(242 * sq / n),
        (np.log(prev) - a - c) * 242 / n,
        m[5],
        np.log(prev) * 242 / n,
        m[1],
        (m[4] + 5) / (m[3] + 10),
    )
    return score, m[0], m[1], m[2], m[3], m[6], m[5], m[9]


@njit(cache=True, parallel=True)
def grid(x, y, fields, ym):
    z = np.empty((len(fields), len(C), len(LEVEL), 8))
    for i in prange(len(fields)):
        for c, base in enumerate(C):
            for j, delta in enumerate(LEVEL):
                use = np.minimum(0.75, np.maximum(0.25, base + delta * fields[i]))
                vals = evaluate(x, y, use, ym)
                for k in range(8):
                    z[i, c, j, k] = vals[k]
    return z


def stabilize(v):
    avg = v.copy()
    n = np.ones_like(v)
    for axis in (2, 3):
        for d in (-1, 1):
            use = np.roll(v, d, axis=axis)
            boundary = [slice(None)] * 4
            boundary[axis] = 0 if d == 1 else -1
            use[tuple(boundary)] = -1.0e5
            if axis == 3:
                use[:, :, :, 4] = -1.0e5
            ok = use > -1.0e4
            avg[ok] += use[ok]
            n[ok] += 1
    return np.where(v > -1.0e4, avg / n, -1.0e6)


def axis(f):
    return (*LOGIC, *f.columns)


def search(a, f, q, opts):
    assert (
        sha256(
            (b.HERE / "ROTATION_PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    selections = []
    checks = []
    summary = []
    high = a.meta.S_cut.to_numpy()
    fields = axis(f)
    ym = a.tape.day // 100
    for window in b.WINDOWS:
        t, lo = b.train(a.tape, window)
        n = len(t.day) - lo
        z = []
        separate = []
        for mode in MODES:
            w = engine.sim(t, q["W"], int(t.day[lo]), mode, keep=False)
            base = h.assess(
                w["sharpe"],
                w["mean"],
                w["downside"],
                w["trimmed"],
                w["vol"],
                np.log1p(w["gain"]) * 242 / n,
                w["dd"],
                (w["win"] * w["n"] + 5) / (w["n"] + 10),
            )
            obs = []
            for name in PAIRS:
                p = opts[name]
                x, y, _ = al.getpaths(t, p, int(t.day[lo]), mode)
                values = grid(x, y, signals(t, high, f, lo, x, y), ym[lo : len(t.day)])
                obs.append(values)
                if mode == "matched":
                    independent = min(
                        ((x[:, 7] != 0) & (y[:, 7] == 0)).sum(),
                        ((y[:, 7] != 0) & (x[:, 7] == 0)).sum(),
                    )
                    separate.append(
                        (independent * 242 >= n) and values[0, 0, 0, 7] * 242 >= n * 2
                    )
            v = np.stack(obs)
            assert np.isfinite(v).all()
            np.testing.assert_allclose(
                v[:, :, :, 4, :],
                np.repeat(v[:, :1, :, 4, :], len(fields), axis=1),
                atol=1e-10,
            )
            checks.append(
                dict(
                    window=window,
                    mode=mode,
                    first=t.day[lo],
                    last=t.day[-1],
                    families=len(PAIRS),
                    signals=len(fields),
                    variants=len(PAIRS) * len(C) * (1 + len(fields) * (len(LEVEL) - 1)),
                    sha=su.fingerprint(v),
                    w=base,
                )
            )
            z.append(v)
        v = np.stack(z)
        ref = np.array([r["w"] for r in checks[-len(MODES) :]])
        gain = v[..., 0] - ref[:, None, None, None, None]
        bump = gain - gain[:, :, :, :, 4:5]
        eligible = (v[..., 4] * 242 >= 8 * n).all(axis=0)

        def take(raw):
            return np.where(
                eligible, np.min(raw, axis=0) * 0.6 + np.mean(raw, axis=0) * 0.4, -1e6
            )

        point = take(gain)
        own = take(bump)
        near = stabilize(point)
        relative = stabilize(own)
        focus = np.array(separate)[:, None, None, None]

        def choose(grid, label, mask=True, domain=window):
            xs = np.where(mask, grid, -1e6)
            if xs.max() < -1e4:
                return
            idx = np.unravel_index(xs.argmax(), xs.shape)
            p0, k, c, j = idx
            selections.append(
                dict(
                    window=domain,
                    kind=label,
                    pair=PAIRS[p0],
                    name=fields[k] if LEVEL[j] else "fixed",
                    center=C[c],
                    step=LEVEL[j],
                    score=xs[idx],
                    diverse=bool(separate[p0]),
                    raw=point[idx],
                    own=own[idx],
                    advantage=relative[idx],
                    stability=near[idx],
                )
            )

        nonfixed = np.array(LEVEL) != 0.0
        choose(near, "absolute")
        choose(near, "diverse", focus)
        choose(relative, "increment", nonfixed)
        choose(relative, "increment_diverse", nonfixed & focus)
        choose(near, "fixed", ~nonfixed)
        choose(v[0, ..., 1], "gain", eligible)
        choose(v[0, ..., 5], "sharpe", eligible)
        if window == "reg":
            cross_abs = near.copy()
            cross_delta = relative.copy()
            for i, name in enumerate(PAIRS):
                mask = np.arange(len(PAIRS)) == i
                choose(near, "group_" + name, mask[:, None, None, None])
                for k, field in enumerate(fields):
                    valid = np.where(nonfixed, relative[i, k], -1.0e6)
                    r, c = np.unravel_index(valid.argmax(), valid.shape)
                    summary.append(
                        dict(
                            pair=name,
                            name=field,
                            center=C[r],
                            step=LEVEL[c],
                            increment=valid[r, c],
                            score=near[i, k, r, c],
                            improvement=(valid > 1.0e-10).sum(),
                        )
                    )
        if window in ("long", "recent"):
            np.minimum(cross_abs, near, out=cross_abs)
            np.minimum(cross_delta, relative, out=cross_delta)
            if window == "recent":
                # 跨期仅为后验，必须与按窗口重选的路径分开。
                choose(cross_abs, "span", domain="all")
                choose(cross_delta, "span_delta", nonfixed, domain="all")
        print("当晚分配", window, flush=True)
    return dict(
        rot_choices=pd.DataFrame(selections),
        rot_grid=pd.DataFrame(checks),
        rot_factors=pd.DataFrame(summary),
    )


def choices(frame):
    values = {
        (r.window, r.kind): (r.pair, r.name, r.center, r.step)
        for r in frame.itertuples()
    }
    out = {}
    for (w, k), row in values.items():
        if w in ("reg", "all"):
            out["R_" + k] = {0: row}
            if all((m, k) in values for m in b.EFFECTIVE):
                out["R_walk_" + k] = {d: values[m, k] for m, d in b.EFFECTIVE.items()}
                out["R_prior_" + k] = {0: values["early", k]}
    for name in PAIRS:
        for step, label in ((0.25, "boost"), (-0.25, "shrink")):
            out["R_" + name + "_" + label] = {0: (name, "exclusive", 0.5, step)}
    return out


def describe(opts, series):
    def leg(part):
        raw = {day: getattr(opts[v[0]], part) for day, v in series.items()}
        return raw[0] if 0 in raw else raw

    return b.Pair(leg("left"), leg("right"))


def targets(t, f, high, lo, x, y, series):
    z = signals(t, high, f, lo, x, y)
    dates = t.day[lo : lo + len(x)]
    use = np.zeros(len(dates))
    assert min(series) <= dates[0]
    for when in sorted(series):
        _, name, c, step = series[when]
        mask = dates >= when
        use[mask] = c + (
            step * z[axis(f).index(name), mask] if name != "fixed" else 0.0
        )
    return np.clip(use, 0.25, 0.75)


def view(a, f, opts, series, start=b.G, mode="matched", event=None):
    t = a.tape
    lo = t.day.searchsorted(start)
    p = describe(opts, series)
    if event is None:
        event = np.zeros((len(t.day), 2), np.int8)
    x, y, n = po.independent(
        t, *po.clocks(t, p), lo, len(t.day), SCENES.index(mode), event, event
    )
    use = targets(t, f, a.meta.S_cut.to_numpy(), lo, x, y, series)
    z, r = po.assemble(x, y, use, True)
    g = pd.DataFrame(z, columns=po.DAYS, index=pd.Index(t.day[lo:], name="day"))
    share = np.where((g.held == 0) & (g.orders > 0), g.target, g.left_fraction)
    g["reserved"] = x[:, 9] * share + y[:, 9] * (1.0 - share)
    assert (g.held == (g.bought - g.sold).cumsum()).all()
    assert g.cash.min() >= -1e-10 and (g.sold <= g.held.shift(fill_value=0)).all()
    assert np.all(g.reserved * g.nav <= g.cash + 1e-9)
    assert np.all(g.used <= (g.reserved * g.nav).shift(fill_value=0) + 1e-9)
    assert np.all(g.used <= g.cash.shift(fill_value=1.0) + 1e-9)
    np.testing.assert_allclose(g.cash, 1.0 + (g.release - g.used).cumsum(), atol=1e-9)
    return g, r, n
