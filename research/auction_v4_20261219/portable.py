"""在其他首名、参数邻近值及延迟标签下重复预算检验，始终沿用单仓和独立分支历史。"""

from __future__ import annotations
from copy import copy
from itertools import product
import numpy as np
import pandas as pd

from research.regime_v4_20261219.panel import restore
from research.regime_v4_20261219.inputs import NAMES
from research.regime_v4_20261219.policies import core
from .config import write, STARTS, CUT, DIRECT
from .balance import MAIN, weighted, clipped, lagged
from .guarded import History, BASE, RULE
from .feedback import feedback, signal, peer_gains
from .breadth import high_low, all_atr
from .cohort import collect, HORIZON
from .exposure import stock, scale
from .resilience import quick, compare


def inputs(a, early):
    """只在改变候选分组时重建历史。保留 12 日观察、同日信息与首名排除。"""
    p = restore(early)
    t, j, lead, gate, first = collect(p, a.x)
    ok = gate & ~first & (t + HORIZON < len(a.days))
    t, j, lead = t[ok], j[ok], lead[ok]
    r = np.empty(len(t))
    for k in range(0, len(r), 2048):
        sl = slice(k, k + 2048)
        at = t[sl, None] + np.arange(1, HORIZON + 1)
        batch = p.bars(at, j[sl, None])
        r[sl], _ = peer_gains(batch, lead[sl], a.days[at], 0)
    return p, t, j, r


def states(a, early):
    p, t, j, r = inputs(a, early)
    source = feedback(a)
    windows = {}
    for n in (7, 10, 12, 14, 16, 18, 20, 25, 30):
        atr = all_atr(p, t, j, n)
        stats = high_low(t, atr, r)
        q = pd.DataFrame(
            [
                dict(
                    signal=a.days[i],
                    day=a.days[i + HORIZON],
                    count=count,
                    symmetric=h - low,
                )
                for i, count, h, low in stats
            ]
        )
        if n == 14:
            np.testing.assert_array_equal(q.day, source.day)
            np.testing.assert_allclose(q.symmetric, source.symmetric, atol=1e-10)
        windows[n] = q
    return windows


def neighbors(a, early):
    spreads = states(a, early)
    dates = (20110101,) if early else STARTS[:-1]
    v = {s: quick(a.run(s, BASE)) for s in dates}
    q = []
    for n, g in spreads.items():
        atr = stock(a, n)[0].atr.to_numpy()
        for moving, level in product(
            (5, 10, 15, 20, 25, 30, 40), (3.0, 3.5, 4.0, 4.5, 5.0)
        ):
            flag = signal(a.days, g, n=moving) > 0
            rate = clipped(atr, level)
            for fraction in (0.5, 1.0):
                k = scale(np.where(flag, 1.0 + fraction * (rate - 1.0), 1.0))
                b = weighted(a, k)
                for start in dates:
                    r = quick(b.run(start, BASE))
                    assert r["n"] == v[start]["n"] and r["w"] == v[start]["w"]
                    q.append(
                        dict(
                            start=start,
                            days=n,
                            anchor=level,
                            feedback=moving,
                            shrink=fraction,
                            **compare(v[start], r),
                        )
                    )
    return q


def check_other(a, early):
    data = []
    source = feedback(a)
    flag = signal(a.days, source) > 0
    # 不是候补。当作完全独立的题目，只用同日收盘截面另算首名。
    for i in range(0, len(NAMES), 2):
        b = copy(a)
        b.p = core(a.x, ai=i, bi=i + 1)
        same = (a.p[:, 0] == b.p[:, 0]) & (a.p[:, 0] != 0)
        y = stock(b, 14)[0].atr.to_numpy()
        z = clipped(y)
        previous = clipped(lagged(b))
        options = {
            "active": z,
            "half": 1.0 + 0.5 * (z - 1.0),
            "D20": np.where(flag, z, 1.0),
            "D20half": np.where(flag, 1.0 + 0.5 * (z - 1.0), 1.0),
            "plain": np.ones(len(z)),
            "yesterday": np.where(flag, previous, 1.0),
        }
        tags = f"{NAMES[i]}_{NAMES[i + 1]}"
        for s in STARTS[-1:] if early else STARTS[:-1]:
            for mode in ("matched", "direct", "miss"):
                eligible = (b.days >= s) & (b.p[:, 0] != 0)
                ref = quick(b.run(s, BASE, mode))
                for name, w in options.items():
                    g = weighted(b, scale(w))
                    o = g.run(s, BASE, mode)
                    st = quick(o)
                    assert ref["n"] == st["n"] and ref["w"] == st["w"]
                    data.append(
                        dict(
                            start=s,
                            mode=mode,
                            tag=tags,
                            allocation=name,
                            overlap=(same & eligible).sum(),
                            candidates=eligible.sum(),
                            plain_gain=ref["gain"],
                            plain_dd=ref["dd"],
                            **compare(ref, st),
                        )
                    )
    return data


def allocation(a, early):
    g = feedback(a)
    flag = signal(a.days, g)
    z = clipped(stock(a, 14)[0].atr.to_numpy())
    prior = clipped(lagged(a))
    # 这些测试不替换研究对象。分组、预算、揭示时间各自扰动，避免错把换仓等同于不同预测。
    variants = {
        "plain": np.ones(len(z)),
        "d20": np.where(flag > 0, z, 1.0),
        "exclude_T": np.where(flag > 0, prior, 1.0),
        "both_lag": np.where(signal(a.days, g, delay=1) > 0, prior, 1.0),
        "symmetric_3dp": np.where(flag > 0, np.round(z, 3), 1.0),
        "middle": np.where(flag > 0, np.clip(z, 0.75, 1.25), 1.0),
        "always_half": 1 + 0.5 * (z - 1),
    }
    for level in (-0.01, -0.005, -0.0025, 0, 0.0025, 0.005, 0.01):
        variants[f"threshold_{level}"] = np.where(flag > level, z, 1.0)
    for lag in (1, 2, 3, 5, 10, 20, 40, 60):
        variants[f"lag_{lag}"] = np.where(signal(a.days, g, delay=lag) > 0, z, 1.0)
    for name in ["matched", "direct", "floor", "mark5", "mark12"]:
        variants[name] = np.where(signal(a.days, g, name) > 0, z, 1.0)
    robust = g.copy()
    for variant, series in [
        ("median", g.symmetric.rolling(20).median()),
        ("votes", (g.symmetric > 0).rolling(20).mean() - 0.5),
        ("capped", g.symmetric.clip(-0.05, 0.05).rolling(20).mean()),
        ("shorter", g.symmetric.ewm(span=20, min_periods=20, adjust=False).mean()),
    ]:
        robust["test"] = series
        variants[variant] = np.where(signal(a.days, robust, "test", 1) > 0, z, 1.0)
    rows = []
    for s in (20110101,) if early else (20170101, MAIN, CUT, DIRECT):
        for stage, rule in (("v4", BASE), ("mature", RULE)):
            ref = quick(a.run(s, rule))
            for tag, m in variants.items():
                for strength in (0.5, 1.0):
                    b = weighted(a, scale(1.0 + strength * (m - 1.0)))
                    r = quick(b.run(s, rule))
                    rows.append(
                        dict(
                            start=s,
                            path=stage,
                            weight=strength,
                            tag=tag,
                            **compare(ref, r),
                        )
                    )
    return rows


def evaluate():
    alt, grid, pressure = [], [], []
    for early in (False, True):
        a = History(early)
        alt += check_other(a, early)
        grid += neighbors(a, early)
        pressure += allocation(a, early)
    write("portable_ranks", alt)
    write("portable_changes", pressure)
    v = write("portable_parameters", grid)
    out = []
    for region, sub in [
        ("all", v),
        (
            "near",
            v[
                v.days.isin((10, 12, 14, 16, 18, 20))
                & v.anchor.isin((3.5, 4.0, 4.5))
                & v.feedback.isin((10, 15, 20, 25, 30))
            ],
        ),
    ]:
        for (s, k), f in sub.groupby(["start", "shrink"]):
            out.append(
                dict(
                    range=region,
                    start=s,
                    strength=k,
                    n=len(f),
                    positive=(f.relative > 1e-10).sum(),
                    score=(f.score_delta > 1e-10).sum(),
                    higher_dd=(f.dd_delta > 1e-10).sum(),
                    minimum=f.relative.min(),
                    median=f.relative.median(),
                    maximum=f.relative.max(),
                )
            )
    u = write("portable_summary", out)
    print(
        u[(u["range"] == "near") & (u.strength == 0.5)].round(4).to_string(index=False)
    )


if __name__ == "__main__":
    evaluate()
