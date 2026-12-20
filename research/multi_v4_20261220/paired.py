"""双账户同日故障、预算和压力重算。只使用资金已结清时的配比。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from .blend import DUOS
from .counterfactual import stress
from .engine import clock, walk
from .risk import resize
from .rules import SCENES, STRESS
from .search import PERIODS
from .universe import G


@njit(cache=True)
def fast(t, left, lx, right, rx, s, e, scene, shock, w=0.5):
    # 如有同股冲突，仅挡当晚新单。改动不会影响任何更早时刻。独立慢速版另以逐股持仓表检查。
    sx = shock.copy()
    sy = shock.copy()
    x = walk(t, left, lx, s, e, scene, sx, 3)[1]
    y = walk(t, right, rx, s, e, scene, sy, 3)[1]
    a = w
    b = 1.0 - w
    nav = peak = 1.0
    dd = mu = sq = gross = 0.0
    for j in range(e - s):
        if j + 1 < e - s:
            if x[j, 6] and y[j, 20]:
                sx[s + j + 1, 0] = -1
                x = walk(t, left, lx, s, e, scene, sx, 3)[1]
            if y[j, 6] and x[j, 20]:
                sy[s + j + 1, 0] = -1
                y = walk(t, right, rx, s, e, scene, sy, 3)[1]
        prev = nav
        nav = a * x[j, 0] + b * y[j, 0]
        peak = max(peak, nav)
        dd = max(dd, 1.0 - nav / peak)
        gross += 1.0 - (a * x[j, 1] + b * y[j, 1]) / nav
        daily = nav / prev - 1.0
        mu += daily
        sq += daily**2
        if x[j, 5] + y[j, 5] == 0.0 and (x[j, 6] or y[j, 6]):
            a = nav * w / x[j, 0]
            b = nav * (1 - w) / y[j, 0]
    n = e - s
    vol = np.sqrt(max((sq - mu * mu / n) * 242.0 / (n - 1), 0.0))
    return nav - 1.0, dd, vol, mu * 242.0 / n / max(1e-11, vol), gross / n


@njit(cache=True, parallel=True)
def stress_all(t, left, lx, right, rx, s, e, scene, shocks):
    out = np.empty((len(shocks), 5))
    for i in prange(len(shocks)):
        out[i] = fast(t, left, lx, right, rx, s, e, scene, shocks[i])
    return out


def run(t, q, data):
    fault = []
    equal = []
    other = []
    parameter = []
    dist = []
    names = ["gain", "dd", "vol", "sharpe", "mean_gross"]
    frame = data["duo"]
    frame = frame[(frame.part == 0.50) & (frame.year == 0) & frame.reset]
    lo = t.day.searchsorted(G)
    possible = np.flatnonzero((t.day >= G) & (t.code >= 0))
    dates = possible[possible + 1 < len(t.day)] + 1
    rng = np.random.default_rng(20261220091)
    chance = rng.random((4096, len(t.day) - lo))
    zero = np.zeros((len(t.day), 2), np.int8)
    h = np.zeros((len(dates) + 4096, len(t.day), 2), np.int8)
    h[np.arange(len(dates)), dates, 0] = -1
    h[len(dates) :, lo:, :] = -np.int8((chance < 0.05)[:, :, None])
    main = {
        k: stress(t, r, h)[:, [1, 2, 5, 6]]
        for k, r in q.items()
        if k in ("D2", "W", "v4", "S")
    }
    for left_tag, r in DUOS:
        tag = left_tag + "+" + r
        m = frame[frame.tag == tag]

        def clocks(a):
            return *clock(t, resize(q[left_tag], a)), *clock(t, resize(q[r], a))

        def go(scale=1.0, start=G, mode="matched", stop=0):
            s, e = t.day.searchsorted([start, stop or 20990101])
            return fast(t, *clocks(scale), s, e, SCENES.index(mode), zero)

        for row in m.itertuples():
            np.testing.assert_allclose(
                go(start=row.origin, mode=row.mode),
                [getattr(row, k) for k in names],
                atol=1.0e-10,
            )
        for mode in SCENES:
            other.append(
                dict(tag=tag, mode=mode, **dict(zip(names, go(mode=mode), strict=True)))
            )
        for mode in STRESS:
            for key, index, level in [("vol", 2, 0.15), ("gross", 4, 0.12)]:
                best = 1.0
                val = go(mode=mode)
                lft = 0.20
                rgt = 1.0
                if val[index] > level:
                    for _ in range(28):
                        center = 0.5 * (lft + rgt)
                        z = go(center, mode=mode)
                        if abs(z[index] - level) < abs(val[index] - level):
                            best, val = center, z
                        if z[index] > level:
                            rgt = center
                        else:
                            lft = center
                equal.append(
                    dict(
                        tag=tag,
                        mode=mode,
                        key=key,
                        target=level,
                        mult=best,
                        error=val[index] - level,
                        **dict(zip(names, val, strict=True)),
                    )
                )
        for goal in (0.15, 0.18):
            left = {}
            right = {}
            for w, d in zip(
                ("Pre", "Post24", "Post25"), (G, 20250101, 20260101), strict=True
            ):
                s, e = PERIODS[w]
                prev = go(start=s, stop=e)[2]
                mul = min(1.0, goal / max(prev, 1e-12))
                left[d] = resize(q[left_tag], mul)
                right[d] = resize(q[r], mul)
            for mode in STRESS:
                z = fast(
                    t,
                    *clock(t, left),
                    *clock(t, right),
                    lo,
                    len(t.day),
                    SCENES.index(mode),
                    zero,
                )
                parameter.append(
                    dict(
                        tag=tag,
                        mode=mode,
                        target=goal,
                        **{f"scale_{d}": y.factor for d, y in left.items()},
                        **dict(zip(names, z, strict=True)),
                    )
                )
        out = stress_all(t, *clocks(1.0), lo, len(t.day), 0, h)
        for subset, idx in (
            ("once", slice(None, len(dates))),
            ("miss5", slice(len(dates), None)),
        ):
            got = out[idx]
            fault.append(
                dict(
                    tag=tag,
                    kind=subset,
                    n=len(got),
                    lo=got[:, 0].min(),
                    day=t.day[dates[np.argmin(got[:, 0])]] if subset == "once" else 0,
                    p05=np.quantile(got[:, 0], 0.05),
                    median=np.median(got[:, 0]),
                    p95=np.quantile(got[:, 0], 0.95),
                    maxdd=got[:, 1].max(),
                    dd95=np.quantile(got[:, 1], 0.95),
                    sharpe=np.median(got[:, 3]),
                )
            )
            for key, values in main.items():
                u = values[idx]
                dist.append(
                    dict(
                        tag=tag,
                        base=key,
                        kind=subset,
                        n=len(got),
                        gain=np.mean(got[:, 0] > u[:, 0]),
                        dd=np.mean(got[:, 1] < u[:, 1]),
                        sharpe=np.mean(got[:, 3] > u[:, 3]),
                    )
                )
    return dict(
        duo_fault=pd.DataFrame(fault),
        duo_calibrated=pd.DataFrame(parameter),
        duo_neutral=pd.DataFrame(equal),
        duo_stress=pd.DataFrame(other),
        duo_beats=pd.DataFrame(dist),
    )
