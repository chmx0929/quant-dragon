"""检验高板是否伴随同日其他合格候选走弱。均为事后观察，不能用未来收益生成交易指令。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.auction_v4_20261219.cohort import HORIZON, collect
from research.auction_v4_20261219.combine import heat_flags
from research.auction_v4_20261219.peers import values
from research.regime_v4_20261219.panel import restore

from .accounts import MAIN, L, daily, init, known_high


def outcomes(a, q, early, z):
    """在 1 元预算下单独跟踪每个机会，假设开盘价两边均可用。未穿价计零，未售只作盯市。"""
    p = restore(early)
    t, j, lead, gate, first = collect(p, a.x)
    ok = (
        gate
        & (t + HORIZON < len(a.days))
        & (a.days[t] >= (20110101 if early else 20170101))
    )
    t, j, lead, first = t[ok], j[ok], lead[ok], first[ok]
    cold, hot = heat_flags(a)
    if not early:
        classify = np.where(
            known_high(z, a), "mature", np.where(hot, "young_effect", "none")
        )
    else:
        classify = np.where(hot, "early_high", "none")
    pairs = np.array([[0.0, 0.0], [0.0, 2.0], [1.0, 2.0]])
    y = np.empty((len(t), len(pairs), 6))
    for i in range(0, len(t), 2048):
        sl = slice(i, i + 2048)
        period = t[sl, None] + np.arange(1, HORIZON + 1)
        bars = p.bars(period, j[sl, None])
        y[sl] = values(bars, lead[sl], cold[t[sl]], a.calm[period], pairs)
    info = []
    for k, name in enumerate(("v4", "R25", "R25_L50")):
        # 共用同一组信号日期。即使没拿到首名的成交，也照常衡量其他股票。
        survey = pd.DataFrame(
            dict(
                signal=a.days[t],
                revealed=a.days[t + HORIZON],
                branch=np.where(lead, "A", "B"),
                group=np.where(first, "first", "other"),
                heat=classify[t],
                ret=y[:, k, 0],
                entered=y[:, k, 1],
                done=y[:, k, 2],
            )
        )
        daily = (
            survey.groupby(["signal", "revealed", "branch", "group", "heat"])
            .agg(
                n=("ret", "size"),
                filled=("entered", "sum"),
                completed=("done", "sum"),
                win=("ret", lambda x: (x > 1e-11).sum()),
                average=("ret", "mean"),
            )
            .reset_index()
        )
        daily.insert(0, "quote", name)
        info.append(daily)
    return pd.concat(info, ignore_index=True)


def summary(frame):
    rows = []
    for name, start, stop in [
        ("early", 20110101, 20170101),
        ("previous", 20170101, MAIN),
        ("event", MAIN, 20220101),
        ("later", 20220101, 20270101),
        ("main", MAIN, 20270101),
    ]:
        sample = frame[(frame.signal >= start) & (frame.revealed < stop)]
        for (quote, branch, group, label), m in sample.groupby(
            ["quote", "branch", "group", "heat"]
        ):
            rows.append(
                dict(
                    period=name,
                    quote=quote,
                    branch=branch,
                    group=group,
                    heat=label,
                    days=len(m),
                    offers=m.n.sum(),
                    filled=m.filled.sum(),
                    done=m.completed.sum(),
                    wins=m.win.sum(),
                    mean=m.average.mean(),
                    median=m.average.median(),
                    positive=m.average.gt(1e-11).sum(),
                    negative=m.average.lt(-1e-11).sum(),
                )
            )
    return pd.DataFrame(rows)


def pairs_on_dates(f, a, q, z):
    """同一年、同分支找过去和未来各最近的非高板信号，仅供回顾；不进入决策。"""
    active = daily(q[L])
    target = f[(f.signal >= MAIN) & (f.signal < 20220101)]
    rows = []
    for label, s in target.groupby("quote"):
        expr = s.pivot(
            index=["signal", "branch", "heat"], columns="group", values="average"
        ).reset_index()
        expr = expr[expr["first"].notna()].copy()
        for _, rec in expr[expr.heat == "young_effect"].iterrows():
            yes = expr[
                (expr.branch == rec.branch)
                & (expr.signal // 10000 == rec.signal // 10000)
                & (expr.heat == "none")
            ]
            days = yes.signal.to_numpy()
            ix = days.searchsorted(rec.signal)
            comparison = yes.iloc[max(ix - 1, 0) : ix + 1]
            assert len(comparison) > 0
            row = dict(
                quote=label,
                signal=rec.signal,
                branch=rec.branch,
                order_L50=bool(active.order.loc[rec.signal]),
                controls="|".join(comparison.signal.astype(str)),
            )
            for key in ["first", "other"]:
                row[key] = rec[key]
                row["peer_" + key] = comparison[key].mean()
                row["delta_" + key] = rec[key] - row["peer_" + key]
            rows.append(row)
    return pd.DataFrame(rows)


def study(a, q, z):
    earlier, t = init(True)
    frame = pd.concat(
        [outcomes(earlier, t, True, z), outcomes(a, q, False, z)], ignore_index=True
    )
    return dict(
        other_daily=frame,
        other_summary=summary(frame),
        adjacent=pairs_on_dates(frame, a, q, z),
    )
