"""信号晚状态与真实成交资料分开记录，检查整笔成交证据及各交易阶段的对数贡献。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

from research.rotation_v4_20261220 import stress

from .. import common as c

STEPS = ("entry", "overnight", "holding", "exit_day")


def changes(src, nav, orders, plans):
    # 每份实际份额按首次买入日和实际卖出日独立记账，最后才按同一信号合并。
    # 当天归因权重之和等于当天对数收益，其他持股的价格不会被归给这笔。
    codes = {k: i for i, k in enumerate(src.names)}
    ns = nav.nav.to_numpy()
    delta = np.diff(np.r_[1.0, ns])
    f = np.divide(
        np.diff(np.log(np.r_[1.0, ns])),
        delta,
        out=1 / np.r_[1.0, ns[:-1]],
        where=abs(delta) > 1e-11 * np.r_[1.0, ns[:-1]],
    )
    start = src.lo(nav.day.iloc[0])
    bank = {
        (s.day, s.symbol, s.wallet): s.freeze
        for s in plans.itertuples()
        if s.freeze > 0
    }
    bought = {}
    attr = defaultdict(lambda: np.zeros(4))
    daily = np.zeros_like(ns)
    t = src.t.bars
    for s in orders.loc[orders.px > 0].sort_values("day", kind="stable").itertuples():
        i = src.lo(s.day)
        j = codes[s.symbol]
        key = (s.signal, s.symbol, s.wallet)
        if s.action == "buy":
            units = bank[key] / (s.quote * 0.01 * t[i, j, 7])
            bought[key] = (i, units)
            amount = units * (t[i, j, 8] - s.px * 0.01 * t[i, j, 7])
            daily[i - start] += amount
            attr[s.signal][0] += amount * f[i - start]
        else:
            entry, units = bought[key]
            units *= s.ratio
            assert i > entry
            for day in range(entry + 1, i + 1):
                opening = t[day, j, 1] * 0.01 * t[day, j, 7]
                if not opening > 0:
                    opening = t[day - 1, j, 8]
                close = s.px * 0.01 * t[i, j, 7] if day == i else t[day, j, 8]
                gap = units * (opening - t[day - 1, j, 8])
                after = units * (close - opening)
                daily[day - start] += gap + after
                attr[s.signal][1] += gap * f[day - start]
                attr[s.signal][3 if day == i else 2] += after * f[day - start]
    np.testing.assert_allclose(daily, delta, atol=1e-8, rtol=0)
    np.testing.assert_allclose(
        sum(x.sum() for x in attr.values()), np.log(ns[-1]), atol=1e-8, rtol=0
    )
    return attr


def state(src, s):
    m = src.macro
    score = src.feed.m[s, 1] * 100
    market = src.feed.m[s, 7] * 100
    # 额相对过去 60 天均值。仅用于分组，不把分组应用到交易或后续选参。
    relative = m.amount.iloc[s] / m.amount.iloc[s - 60 : s].mean()
    trend = m.sse.iloc[s] / m.sse.iloc[s - 20] - 1
    return dict(
        M1=score,
        M7=market,
        sign="weak" if score < 0 else "strong",
        band="near" if abs(score) <= 5 else "other",
        turn=relative,
        volume="active" if relative >= 1 else "light",
        sse20=trend,
        index="rally" if trend >= 0 else "decline",
        height=int(m.board.iloc[s]),
        high="6+" if m.board.iloc[s] >= 6 else "1-5",
        cool=int(src.t.calm[s]),
        weak=int(src.t.weak[s]),
        risk=int(src.t.skip[s]),
        active=int(src.feed.hist[s, 19] > 0),
    )


def run(data, t):
    src = c.strict(data)
    out = c.collection()
    alerts = stress.alerts(src).set_index("signal")
    assert not alerts.hits.any()
    for (b, k), g in t["nav"].groupby(["start", "tag"], sort=False):

        def piece(name):
            v = t[name]
            return v[(v.start == b) & (v.tag == k)]

        deals = piece("deals")
        orders = piece("orders")
        proof = piece("evidence")
        atr = changes(src, g, orders, piece("plans"))
        info = dict(tag=k, start=b)
        for deal in deals.itertuples():
            sig = deal.signal
            rows = proof[(proof.signal == sig) & (proof.px > 0)]
            buy = rows.loc[rows.side == "buy"]
            sell = rows.loc[rows.side == "sell"]
            assert len(buy) and len(sell)
            assert abs(deal.growth - atr[sig].sum()) < 1e-8
            intraday = rows[~rows.direct]
            alert = alerts.loc[sig]
            x = state(src, src.lo(sig))
            out["entries"].append(
                dict(
                    **info,
                    signal=sig,
                    buy=deal.buy,
                    sell=deal.sell,
                    symbol=deal.symbol,
                    leg=int(deal.leg),
                    win=deal.win,
                    ret=deal.ret,
                    part=deal.fraction,
                    **x,
                    headline=bool(alert.case + alert.review + alert.unlock),
                    buy_verified=buy.direct.all(),
                    sell_verified=sell.direct.all(),
                    both=rows.direct.all(),
                    tickets=len(rows),
                    intraday=len(intraday),
                    low_depth=intraday.depth.min() if len(intraday) else 0,
                    thin=len(intraday) and intraday.depth.min() < 5 or False,
                    not_first=(rows.gap > 0).any(),
                    growth=deal.growth,
                    **dict(zip(STEPS, atr[sig], strict=True)),
                )
            )
    z = pd.DataFrame(out["entries"])
    for (b, k), d in z.groupby(["start", "tag"], sort=False):
        total = d.growth.sum()
        out["coverage"].append(
            dict(
                start=b,
                tag=k,
                n=len(d),
                buys=d.buy_verified.sum(),
                sells=d.sell_verified.sum(),
                both=d.both.sum(),
                some_intraday=(~d.both).sum(),
                intraday=d.intraday.sum(),
                thin=d.thin.sum(),
                alerts=d.headline.sum(),
                unmatched=d.not_first.sum(),
                growth=total,
                covered=d.loc[d.both, "growth"].sum(),
                partial=d.loc[~d.both, "growth"].sum(),
                **{n: d[n].sum() for n in STEPS},
            )
        )
        for var in (
            "leg",
            "sign",
            "band",
            "index",
            "volume",
            "high",
            "cool",
            "weak",
            "risk",
            "active",
            "both",
            "thin",
            "headline",
        ):
            for key, x in d.groupby(var, sort=False):
                out["segments"].append(
                    dict(
                        tag=k,
                        start=b,
                        dimension=var,
                        level=str(key),
                        n=len(x),
                        w=x.win.sum(),
                        avg=x.ret.mean(),
                        log_gain=x.growth.sum(),
                        weight=x.part.mean(),
                        share=x.growth.sum() / total,
                    )
                )
    return c.join(out)
