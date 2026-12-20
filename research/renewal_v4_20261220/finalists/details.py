"""冻结计划后，在相同日历下对照交易时点、成交、同风险与年度成绩。"""

from __future__ import annotations

import numpy as np

from research.exit_v4_20261220 import accounts
from research.rotation_v4_20261220 import auctionproof

from .. import bounds, execution, integrity, ledger, performance
from .. import common as c
from ..independent_exit import archive as previous
from ..inputs import DIRECT, FIRST, OLD
from . import grid
from . import library as lib


def historical(data, early, config, out):
    for group, src, periods in (
        ("old", c.none(c.raw(early)), (("early", 20110101, None),)),
        (
            "recent",
            c.strict(data),
            (
                ("past", 20170103, FIRST),
                ("all", 20170103, None),
                ("old_v4", 20200101, None),
                ("pre", FIRST, DIRECT),
                ("year25", DIRECT, 20260101),
                ("year26", 20260101, None),
            ),
        ),
        (
            "reference",
            c.raw(data),
            (("v4_legacy", 20200101, None), ("legacy", FIRST, None)),
        ),
    ):
        for k, s, p in lib.books(src, config):
            for name, b, stop in periods:
                stat, y, *_ = c.simulate(s, k, p, b, end=stop)
                g = c.derive(y)
                info = dict(
                    tag=k, group=group, section=name, begin=g.index[0], end=g.index[-1]
                )
                out["history"].append(performance.note(stat, g, **info))
                out["calendar"].extend(ledger.annual(k, g, section=name))
    print("早期与分段对照", flush=True)


def verify_dates(s, config):
    """验证调拨特征逐日前缀和分期选参的生效日期，物理去掉之后的全部输入。"""
    x = grid.factors(s)
    from .. import rules

    plans = grid.schedules(s, config)
    matrix, index = rules.book(s.t, plans["FR"])
    seq = [
        config.loc[config.tag == k, rules.COLUMNS].to_numpy()
        for k in ("R1", "R2", "R3")
    ]
    for i in range(len(x.days)):
        day = x.days[i]
        for j, n in ((9, 3), (10, 5)):
            assert (
                abs(x.feed.m[i, j] - s.feed.m[max(0, i - n + 1) : i + 1, 1].mean())
                < 1e-13
            )
        if s.t.code[i] >= 0:
            step = int(day >= DIRECT) + int(day >= 20260101)
            np.testing.assert_array_equal(matrix[index[i]], seq[step][s.t.leg[i]])
    cuts = [s.days[i] for i in range(1, len(s.days), 31)] + [FIRST, DIRECT, 20260101]
    for end in cuts:
        pre = s.trim(end)
        q = grid.factors(pre)
        np.testing.assert_array_equal(q.feed.m, x.feed.m[: len(pre.days)])
        short = grid.schedules(pre, config)
        for key in plans:
            a, r = rules.book(s.t, plans[key])
            aa, rr = rules.book(pre.t, short[key])
            np.testing.assert_array_equal(a[r[: len(rr)]], aa[rr])
    return dict(
        days=len(x.days),
        prefix=len(cuts),
        plans=len(plans),
        signals=int((s.t.code >= 0).sum()),
    )


def check_pairs(result):
    # 核对双侧合计、老方案封存数字、按年复利及明细成交。
    refs = previous.read("details", "summary")
    d = result["summary"]
    for key in ("gain", "win", "dd", "n", "sharpe", "w"):
        both = d.merge(refs, on=["tag", "start"], validate="one_to_one")
        assert len(both) >= 22
        np.testing.assert_allclose(
            both[key + "_x"], both[key + "_y"], atol=1e-8, rtol=0
        )
    x = result["price_summary"]
    same = x[x.bound == "same"].merge(d, on=["tag", "start"], validate="one_to_one")
    np.testing.assert_allclose(same.gain_x, same.gain_y, rtol=0, atol=1e-9)
    assert len(same) == len(d)
    for v in d.itertuples():
        cut = result["annual"]
        y = cut[(cut.tag == v.tag) & (cut.start == v.start)]
        assert abs(y.loc[y.year == 0, "gain"].item() - v.gain) < 1e-9
        y = y[y.year > 0]
        assert abs((1 + y.gain).prod() - 1 - v.gain) < 1e-9
        assert y.n.sum() == v.n and y.w.sum() == v.w
    orders = result["orders"]
    assert not orders.st.any()
    fills = orders[orders.px > 0]
    buy = fills[fills.action == "buy"]
    assert len(buy) and (buy.day > buy.signal).all() and (buy.px <= buy.quote).all()
    sale = fills[fills.action == "sell"]
    assert (
        len(sale) and (sale.day > sale.decided).all() and (sale.px >= sale.quote).all()
    )
    assert len(buy) + len(sale) == len(fills)
    days = (
        buy.groupby(["tag", "start", "signal", "symbol", "wallet"])
        .day.first()
        .rename("entry")
    )
    final = sale.join(days, on=["tag", "start", "signal", "symbol", "wallet"])
    assert (final.day > final.entry).all()
    assert result["proof"].no_minute.sum() == 0
    return result


def run(data, early, raw, config):
    grid.check()
    src = c.strict(data)
    q = auctionproof.quotes(data)[0]
    out = c.collection()
    out["timing"].append(verify_dates(src, config))
    historical(data, early, config, out)
    prices = c.collection()
    for b in lib.CUTS:
        for k, s, p in lib.books(src, config):
            info = dict(tag=k, start=b)
            stat, g, t = c.details(s, k, p, raw, b)
            out["summary"].append(performance.note(stat, g, **info))
            out["annual"].extend(ledger.annual(k, g, start=b))
            if b == FIRST:
                performance.continuous(out, k, g)
            for table in ("orders", "triggers", "states", "nav", "deals", "plans"):
                out[table].append(t[table].assign(**info))
            for m in ("matched", "joint_late"):
                out["oracle"].append(
                    dict(**info, mode=m, **c.verify(s, k, p, raw, b, m))
                )
                if k not in OLD:
                    out["prefix"].append(
                        dict(**info, mode=m, **integrity.prefix(s, p, m, b))
                    )
            view, ev, path = execution.proof(s, raw, q, g, t)
            out["proof"].append(dict(**info, **view))
            out["evidence"].append(ev.assign(**info))
            out["path"].append(path.assign(**info))
            for r in accounts.risk(g, verify=True):
                out["risk"].append(dict(**info, **r))
            for mark in ("same", "all", "bound_late", "bar_open"):
                bounds.replay(s, raw, b, k, p, mark, prices)
        print("明细、穿价和账户截断", b, len(lib.ALL), flush=True)
    out.update({"price_" + k: v for k, v in prices.items()})
    return check_pairs(c.join(out))
