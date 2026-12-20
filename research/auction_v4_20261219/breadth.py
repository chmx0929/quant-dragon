"""在当时同日有资格的独立机会中反证高振幅偏好。不能把独立收益连乘当作账户。"""

from __future__ import annotations
import numpy as np

from research.regime_v4_20261219.panel import restore
from .config import DIRECT, write
from .cohort import collect, HORIZON, means
from .peers import values
from .exposure import scale
from .balance import plans, clipped, blend, MAIN
from .guarded import History, BASE


def all_atr(p, t, j, n=14):
    i = np.maximum(t[:, None] - np.arange(n), 0)
    s = j[:, None]
    ref, op, h, lo = [
        p.arrays[c][i, s].astype(float) for c in ("ref", "open", "high", "low")
    ]
    valid = (t >= n - 1) & (
        (ref > 0) & (op > 0) & (h >= lo) & (lo > 0) & (p.f[i, s, 8] > 0)
    ).all(axis=1)
    v = np.mean(
        100 * (np.maximum(ref, h) - np.minimum(ref, lo)) / np.maximum(1.0, ref), axis=1
    )
    return np.where(valid, v, np.nan)


def collect_all(early):
    a = History(early)
    p = restore(early)
    t, j, lead, gate, first = collect(p, a.x)
    complete = t + HORIZON < len(a.days)
    t, j, lead, gate, first = [q[complete] for q in (t, j, lead, gate, first)]
    y = np.empty((len(t), 2, 6))
    for start in range(0, len(t), 4096):
        subset = slice(start, start + 4096)
        idx = t[subset, None] + np.arange(1, HORIZON + 1)
        q = p.bars(idx, j[subset, None])
        y[subset] = values(
            q,
            lead[subset],
            a.cool[t[subset]],
            a.calm[idx],
            np.array([[0.0, 0.0], [0.5, 2.0]]),
        )
    atr = all_atr(p, t, j)
    weights, f = plans(a)
    z = clipped(atr)
    market = f.market.to_numpy()[t]
    k = {
        "active": scale(z),
        "balance": scale(blend(z, market)),
        "market": scale(market),
        "local": scale(np.clip(z, 0.75, 1.25)),
    }
    for key, v in k.items():
        check = gate & first
        np.testing.assert_array_equal(v[check], weights[key][t[check]])
    return a, t, lead, gate, first, atr, y, k


def section(days, k, pnl):
    # 同日按 1 元平均预留，对照日内按倍率再分配的 1 元。控制日期、市场状态和当日机会数。
    baseline = means(days, pnl)
    amount = means(days, k)
    profit = means(days, pnl * k)
    return baseline, amount, profit


def period_list(early):
    if early:
        return [("early", 20110101, 20170101)]
    return [
        ("dev", 20170101, 20240101),
        ("main", MAIN, 20270101),
        ("recent", 20240101, 20270101),
        ("direct", DIRECT, 20270101),
    ]


def high_low(days, raw, profits):
    out = []
    # 每日分别取有效样本中最高和最低的三分之一，至少 6 只。边界相同的振幅不拆分。
    for i in np.unique(days):
        ok = (days == i) & np.isfinite(raw)
        v = raw[ok]
        r = profits[ok]
        if len(v) < 6:
            continue
        lo, hi = np.quantile(v, [1 / 3, 2 / 3])
        if hi <= lo:
            continue
        out.append((i, len(v), np.mean(r[v >= hi]), np.mean(r[v <= lo])))
    return out


def evaluate(early):
    a, t, lead, gate, first, atr, y, weights = collect_all(early)
    rows, spreads, cohorts = [], [], []
    for label, lo, hi in period_list(early):
        boundary = (a.days[t] >= lo) & (a.days[t + HORIZON] < hi)
        order = (
            a.frame(lo, BASE, stop=hi).order.reindex(a.days, fill_value=0).to_numpy()[t]
            == 1
        )
        for group, mask in (
            ("top", first & gate),
            ("idle", first & gate & order),
            ("busy", first & gate & ~order),
            ("gate", ~first & gate),
            ("free", ~first & ~gate),
            ("closed_first", first & ~gate),
        ):
            for branch, leg in (
                ("both", np.ones(len(t), bool)),
                ("A", lead),
                ("B", ~lead),
            ):
                ok = boundary & mask & leg
                if not ok.any():
                    continue
                days = t[ok]
                key = dict(period=label, group=group, branch=branch)
                for side, path in enumerate(("v4", "mature")):
                    pnl, buy, exit_ = y[ok, side, :3].T
                    for name, k in weights.items():
                        r, m, g = section(days, k[ok], pnl)
                        # 比较同段平均预算和每日固定预算。这两种归一化都仅供机制检验。
                        excess = g / m.mean() - r
                        intra = g / m - r
                        rows.append(
                            dict(
                                **key,
                                path=path,
                                allocation=name,
                                n=len(days),
                                days=len(m),
                                known=np.isfinite(atr[ok]).sum(),
                                bought=buy.sum(),
                                carried=(buy - exit_).sum(),
                                mean=r.mean(),
                                mult=m.mean(),
                                raw=(g - r).mean(),
                                normalized=excess.mean(),
                                within=intra.mean(),
                                up=(intra > 1e-10).sum(),
                                down=(intra < -1e-10).sum(),
                            )
                        )
                    if path == "v4" and group in ("gate", "free"):
                        spread = high_low(days, atr[ok], pnl)
                        if spread:
                            h = np.array(spread)
                            diff = h[:, 2] - h[:, 3]
                            spreads.append(
                                dict(
                                    **key,
                                    days=len(h),
                                    n=h[:, 1].sum(),
                                    high=h[:, 2].mean(),
                                    low=h[:, 3].mean(),
                                    edge=diff.mean(),
                                    median=np.median(diff),
                                    up=(diff > 1e-10).sum(),
                                    down=(diff < -1e-10).sum(),
                                )
                            )
                    if branch == "both" and path == "v4":
                        for low, high in [
                            (0.0, 3.0),
                            (3.0, 4.0),
                            (4.0, 5.0),
                            (5.0, 6.0),
                            (6.0, 100.0),
                        ]:
                            chosen = (atr[ok] >= low) & (atr[ok] < high)
                            if chosen.any():
                                r = means(days[chosen], pnl[chosen])
                                cohorts.append(
                                    dict(
                                        **key,
                                        low=low,
                                        high=high,
                                        n=chosen.sum(),
                                        days=len(r),
                                        pnl=r.mean(),
                                        filled=buy[chosen].sum(),
                                        positive=(pnl[chosen] > 1e-10).sum(),
                                    )
                                )
    return rows, spreads, cohorts


if __name__ == "__main__":
    m, e = evaluate(False), evaluate(True)
    proof = write("breadth", m[0] + e[0])
    write("breadth_spread", m[1] + e[1])
    write("breadth_bucket", m[2] + e[2])
    q = proof[
        (proof.branch == "both")
        & (proof.path == "v4")
        & (proof.allocation == "balance")
    ]
    print(
        (q.pivot(index="period", columns="group", values="normalized") * 10000)
        .round(2)
        .to_string()
    )
