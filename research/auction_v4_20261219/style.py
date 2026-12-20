"""用昨日的主板股票分组观察今日风格差，用已过期的候选观察延迟反馈。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.regime_v4_20261219.panel import restore
from .config import HERE, filehash, write, table, STARTS, DIRECT
from .exposure import scale, replay, stats, use
from .guarded import History
from .balance import plans as base_plans, clipped, lagged, MAIN, ROUTES, exhaustive
from .breadth import collect_all, high_low
from .cohort import HORIZON
from .evaluate import intervals

PIN = "a9b9d9c6a4fce80be4f0e0712ed408964f306e924c4b559478145b39830b863a"
FOCUS = (
    "plain",
    "active",
    "market20",
    "mature20",
    "both",
    "each",
    "balance20",
    "current",
    "previous",
    "contrary",
    "budget20",
    "soft",
)


def market(early):
    """前十四日必须有效，组别只用前一天及以前的信息，在 d 日收盘后记录两组涨幅。"""
    assert filehash(HERE / "STYLE_PLAN.md") == PIN
    p = restore(early)
    a = p.arrays
    rows = []
    roll = np.full((14, len(p.codes)), np.nan)
    for i, day in enumerate(p.days):
        record = {"day": int(day)}
        if i >= 14:
            activity = roll.mean(axis=0)
            at = (p.valid[i - 1]) & np.isfinite(activity)
            if at.sum() >= 100:
                q1, q2 = np.quantile(activity[at], [1 / 3, 2 / 3])
                r = p.f[i, :, 0].astype(float)
                known = p.valid[i] & np.isfinite(r) & (a["open"][i] > 0)
                hi = known & at & (activity >= q2)
                lo = known & at & (activity <= q1)
                if min(hi.sum(), lo.sum()) >= 25 and q1 < q2:
                    record.update(
                        nhigh=int(hi.sum()),
                        nlow=int(lo.sum()),
                        low=q1,
                        high=q2,
                        hi=r[hi].mean(),
                        lo=r[lo].mean(),
                        spread=r[hi].mean() - r[lo].mean(),
                        median=np.median(r[hi]) - np.median(r[lo]),
                        breadth=(r[hi] > 0).mean() - (r[lo] > 0).mean(),
                    )
        rows.append(record)
        r, o, h, lo = [
            a[key][i].astype(float) for key in ("ref", "open", "high", "low")
        ]
        ok = (
            (r > 0)
            & (o > 0)
            & (lo > 0)
            & np.isfinite(h)
            & (h >= lo)
            & (p.f[i, :, 8] > 0)
        )
        roll[i % 14] = np.where(
            ok,
            100 * (np.maximum(r, h) - np.minimum(r, lo)) / np.maximum(r, 1.0),
            np.nan,
        )
    return pd.DataFrame(rows)


def reveal(early):
    a, t, lead, gate, first, atr, y, k = collect_all(early)
    q = gate & ~first
    completed = high_low(t[q], atr[q], y[q, 0, 0])
    # 每一天都在固定观察期结束时揭示。即使某条卖出较早，也不能提前计入。
    return pd.DataFrame(
        [
            dict(
                signal=a.days[day],
                day=a.days[day + HORIZON],
                count=n,
                high=h,
                low=low,
                peer=h - low,
            )
            for day, n, h, low in completed
        ]
    )


def state(a):
    assert filehash(HERE / "STYLE_PLAN.md") == PIN

    def hist(name):
        t = table(name)
        return t[t.day.between(a.days[0], a.days[-1])].reset_index(drop=True)

    f = hist("style_market")
    g = hist("style_reveal")
    np.testing.assert_array_equal(a.days, f.day)
    np.testing.assert_array_equal(
        a.days.searchsorted(g.signal) + HORIZON, a.days.searchsorted(g.day)
    )
    for n in (1, 3, 5, 10, 15, 20, 25, 30, 40, 50, 60):
        f[f"past{n}"] = f.spread.rolling(n).mean()
        f[f"peer{n}"] = (
            g.set_index("day")
            .peer.rolling(n)
            .mean()
            .reindex(a.days, method="ffill")
            .to_numpy()
        )
    return f


def plans(a):
    f = state(a)
    b, info = base_plans(a)
    z = info.stock.to_numpy()
    v = b["balance"]

    def active(key):
        return f[key].to_numpy() > 0.0

    def by(flag, weight=z, off=1.0):
        return np.where(flag, weight, off)

    m = active("past20")
    r = active("peer20")
    prev = clipped(lagged(a))
    current = np.ones(len(z))
    # 今日单日的最简单对照直接取原证券的当日真实振幅。
    q = a.x.bars
    idx = np.flatnonzero((a.p[:, 0] != 0) & (a.days >= 20110101))
    j, k = q.index[np.abs(a.p[idx, 0]).astype(int)].T
    ref, hi, low = q.values[j, k, 0], q.values[j, k, 2], q.values[j, k, 3]
    current[idx] = clipped(100 * (np.maximum(ref, hi) - np.minimum(ref, low)) / ref)
    plans = {
        "plain": b["plain"],
        "active": z,
        "market20": by(m),
        "mature20": by(r),
        "both": by(m & r),
        "each": by(m | r),
        "balance20": by(m, v),
        "current": current,
        "previous": prev,
        "contrary": by(f.past20.to_numpy() <= 0),
        "budget20": by(m, np.clip(z, 0.75, 1.25)),
        "soft": by(m, z, np.sqrt(z)),
        "market_only": by(m, 1.1, 0.9),
        "vote": (by(m) + by(r)) * 0.5,
        "calm": by(m, z, v),
        "cut": by(m, z, np.minimum(1.0, z)),
        "negative": by(m, z, 1 / np.maximum(z, 2 / 3)),
        "median": by(f["median"].rolling(20).mean().to_numpy() > 0),
        "breadth": by(f.breadth.rolling(20).mean().to_numpy() > 0),
        "lag": by(f.past20.shift(1).to_numpy() > 0),
        "oscillation": by(m, prev),
        "confirmed": by(m, 1.25, 0.75),
        "agree": by(
            m & (z >= 1.0), z, by((f.past20.to_numpy() <= 0.0) & (z < 1.0), z, 1.0)
        ),
    }
    for n in (1, 3, 5, 10, 15, 25, 30, 40, 50, 60):
        plans[f"market{n}"] = by(active("past" + str(n)))
        plans[f"mature{n}"] = by(active("peer" + str(n)))
    return {name: scale(w) for name, w in plans.items()}, f


def summaries():
    rows, deals, annual, inputs = [], [], [], []
    for early in (False, True):
        a = History(early)
        options, f = plans(a)
        mask = (a.p[:, 0] != 0) & (a.days >= 20110101)
        g = f.loc[mask, ["day", "spread", "past20", "peer20"]].copy()
        g["code"] = a.x.stocks[abs(a.p[mask, 0]).astype(int)]
        for name in FOCUS:
            g[name] = options[name][mask]
        inputs.append(g)
        for route, rule in ROUTES.items():
            for s in STARTS[-1:] if early else STARTS[:-1]:
                b = a.frame(s, rule)
                for name, w in options.items():
                    focus = name in FOCUS
                    for mode in (
                        ("matched", "direct", "miss", "late", "open", "tick", "adverse")
                        if focus
                        else ("matched",)
                    ):
                        detail = mode == "matched" and s in (MAIN, DIRECT) and focus
                        f, tr, extra = exhaustive(a, w, route, s, mode, detail)
                        rec = dict(start=s, path=route, allocation=name, mode=mode)
                        if mode == "matched":
                            np.testing.assert_allclose(
                                b.gain, f.gain, rtol=1e-10, atol=1e-11
                            )
                            mult = use(f).mean() / use(b).mean()
                            other = replay(a, s, rule, np.full(len(w), mult))
                            extra.update(
                                constant=mult * 0.5,
                                same_dd=other.drawdown.max(),
                                vs_same=f.nav.iloc[-1] / other.nav.iloc[-1] - 1,
                                modified=int(
                                    ((b.fraction - f.fraction).abs() > 1e-10).sum()
                                ),
                            )
                        if detail:
                            annual.extend(dict(**rec, **r) for r in intervals(f))
                            deals.extend(dict(**rec, **r) for r in tr)
                        rows.append(dict(**rec, **stats(f), **extra))
    write("style_year", annual)
    write("style_trades", deals)
    write("style_inputs", pd.concat(inputs, ignore_index=True))
    u = write("style", rows)
    print(
        u[
            (u.path == "v4")
            & (u.start == MAIN)
            & (u["mode"] == "matched")
            & u.allocation.isin(FOCUS)
        ][
            [
                "allocation",
                "gain",
                "dd",
                "worst_dd",
                "mean_weight",
                "vs_same",
                "modified",
            ]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    for name, method in [("style_market", market), ("style_reveal", reveal)]:
        write(name, pd.concat([method(True), method(False)], ignore_index=True))
    summaries()
