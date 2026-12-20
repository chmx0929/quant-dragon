"""固定留现、事后同波动和仅依赖历史的资金缩放。全空才可转让现金，所有股数保持不变。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit

from research.multi_v4_20261220 import metrics, reserve

from . import basis as b
from . import catalog as cat
from . import reports


@njit(cache=True)
def parked(y, c, units, ratio):
    amount = 1.0
    scale = ratio
    locked = 1.0 - ratio
    out = np.zeros((len(y), 4))
    for i in range(len(y)):
        amount = locked + scale * y[i]
        out[i, 0] = amount
        out[i, 1] = locked + scale * c[i]
        out[i, 2] = locked
        out[i, 3] = scale
        if units[i] == 0:
            scale = ratio * amount / y[i]
            locked = (1.0 - ratio) * amount
    return out


def metric(path, what):
    y = path[:, 0]
    if what == "vol":
        return (y / np.r_[1.0, y[:-1]] - 1).std(ddof=1) * np.sqrt(242)
    if what == "gross":
        return np.mean(1.0 - path[:, 1] / y)
    if what == "down":
        return np.sqrt(242 * np.mean(np.minimum(0.0, y / np.r_[1.0, y[:-1]] - 1) ** 2))
    raise ValueError(what)


def scale(g, what, target):
    original = (g.nav.to_numpy(), g.cash.to_numpy(), g.held.to_numpy())
    if what == "fixed":
        return target, parked(*original, target)
    if metric(parked(*original, 1.0), what) < target:
        return 1.0, parked(*original, 1.0)
    lo = 0.0
    hi = 1.0
    for _ in range(40):
        mid = (hi + lo) * 0.5
        if metric(parked(*original, mid), what) < target:
            lo = mid
        else:
            hi = mid
    z = parked(*original, lo)
    assert abs(metric(z, what) - target) < 1e-9
    return lo, z


def rewrite(g, z):
    assert (z[:, 1] >= z[:, 2] - 1e-10).all()
    assert np.allclose(
        np.diff(z[:, 2:], axis=0)[g.held.to_numpy()[:-1] > 0], 0.0, atol=1.0e-11
    )
    x = g[
        [
            "bought",
            "sold",
            "won",
            "orders",
            "held",
            "delayed",
            "used",
            "release",
            "added",
        ]
    ].copy()
    x["nav"] = z[:, 0]
    x["cash"] = z[:, 1]
    x["used"] *= z[:, 3]
    x["release"] *= z[:, 3]
    x["gross"] = 1.0 - x.cash / x.nav
    assert np.all(x.used <= x.cash.shift(fill_value=1) - z[:, 2] + 1e-9)
    np.testing.assert_allclose(x.cash, 1.0 + (x.release - x.used).cumsum(), atol=1e-9)
    np.testing.assert_allclose(
        np.diff(np.r_[1.0, x.nav]), z[:, 3] * np.diff(np.r_[1.0, g.nav]), atol=1e-9
    )
    return x


def relative(a, q, opts):
    summary = []
    annual = []
    for mode in ("matched", "joint"):
        for tag in cat.PROBES:
            g, _ = reports.view(a, q, opts, tag, b.G, mode)
            for kind, target in (
                ("fixed", 1.0),
                ("fixed", 0.75),
                ("vol", 0.15),
                ("vol", 0.18),
                ("gross", 0.14),
                ("down", 0.10),
            ):
                ratio, z = scale(g, kind, target)
                x = rewrite(g, z)
                r = metrics.measure(x)
                summary.append(
                    dict(
                        tag=tag,
                        mode=mode,
                        kind=kind,
                        target=target,
                        met=metric(z, kind) >= target - 1e-9
                        if kind != "fixed"
                        else True,
                        ratio=ratio,
                        **r,
                    )
                )
            for level in (0.12, 0.15, 0.18):
                for length in (121, 242, 484):
                    z = reserve.intervals(g, level, length)
                    if length == 242 and level == 0.15:
                        reference = reserve.streaming(g, level, length)
                        np.testing.assert_allclose(z, reference, rtol=1e-9, atol=1e-9)
                        for cut in (119, 121, 122, 242, 484, 650, 840):
                            np.testing.assert_allclose(
                                z[:cut],
                                reserve.intervals(g.iloc[:cut], level, length),
                                rtol=1e-9,
                                atol=1e-9,
                            )
                    x = rewrite(g, z)
                    annual.extend(
                        dict(tag=tag, mode=mode, target=level, lookback=length, **k)
                        for k in metrics.years(x)
                    )
    return dict(equal=pd.DataFrame(summary), risk_years=pd.DataFrame(annual))
