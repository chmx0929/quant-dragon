"""三个原始方案、拆分对照、独立净值统计和清账。信号只影响下一交易日。"""

from __future__ import annotations

from copy import copy

import numpy as np
import pandas as pd

from research.auction_v4_20261219.balance import MAIN, weighted
from research.auction_v4_20261219.combine import designs
from research.auction_v4_20261219.config import HERE as AUCTION
from research.auction_v4_20261219.config import filehash
from research.auction_v4_20261219.drivers import transactions
from research.auction_v4_20261219.exposure import scale
from research.auction_v4_20261219.guarded import History
from research.auction_v4_20261219.resilience import quick
from research.auction_v4_20261219.risk import diagnostics
from research.auction_v4_20261219.single import checked

from .prices import high, master, name_at

ROOT = AUCTION.parent / "board_v4_20261220"
PIN = "89187751d05fa840c729e3cbefb0960f77c8422b4ae897e4aac3c1651a38ce21"
V = "v4"
H = "hybrid"
X = "L50X_hybrid"
Y = "olderX_hybrid"
L = "L50_hybrid"
SOFT = "L50H_hybrid"
CORE = (V, H, X, Y, L, SOFT)
FROZEN = AUCTION / "combined"


def init(early=False):
    assert __debug__ and filehash(ROOT / "PLAN.md") == PIN
    a = History(early)
    q = designs(a, 20110101 if early else MAIN)
    return a, q


def variant(a, base, *, discount=0, factor=1.0, skip=False, exact=False):
    """只改变入场单。信号开关在空仓发单环节生效，持仓不做被动调仓。"""
    _, (_, rule, k) = base
    b = copy(a)
    b.p = a.p.copy()
    b.p[:, 1] -= np.broadcast_to(discount, (len(k),))
    b.p[np.broadcast_to(skip, (len(k),)), 0] = 0
    k = k * factor
    if not exact:
        k = scale(k)
    assert (k > 0).all() and k.max() <= 1.25
    return b, (weighted(b, k), rule, k)


def brief(design, s=MAIN, mode="matched", stop=None, shock=None):
    b, r, _ = design[1]
    f = b.run(s, r, mode, stop, **({"shock": shock} if shock is not None else {}))
    w = quick(f)
    return dict(
        n=w["n"],
        w=w["w"],
        win=w["win"] if w["n"] else np.nan,
        gain=w["gain"],
        dd=w["dd"],
        held=int(f[-1, 6]),
        orders=int(f[:, 7].sum()),
        score=w["score"],
    )


def daily(design, s=MAIN, mode="matched", stop=None):
    b, r, _ = design[1]
    return b.frame(s, r, mode, stop)


def summary(f, prev=1.0, prev_day=0):
    """年初峰值纳入前收，胜笔以模型平仓股票收益判断。回撤为正数幅度。"""
    nav = np.r_[prev, f.nav.to_numpy()]
    dates = np.r_[prev_day, f.index.to_numpy()]
    peaks = np.maximum.accumulate(nav)
    draw = 1 - nav / peaks
    j = draw.argmax()
    i = np.flatnonzero(nav[: j + 1] == peaks[j])[-1]
    end = np.flatnonzero(nav[j:] >= peaks[j])
    sold = f.loc[f.sold.eq(1), "gain"]
    n = len(sold)
    w = int(sold.gt(1e-11).sum())
    assert w == int(f.win.sum())
    return dict(
        first=f.index[0],
        last=f.index[-1],
        n=n,
        w=w,
        win=w / n if n else np.nan,
        gain=nav[-1] / prev - 1,
        cumulative=nav[-1] - 1,
        dd=draw[j],
        peak=dates[i],
        trough=dates[j],
        recovered=dates[j + end[0]] if end.size else 0,
        orders=int(f.order.sum()),
        bought=int(f.bought.sum()),
        carry=int(f.held.iloc[-1]),
        delays=int(f.deferred.sum()),
    )


def split(f, tag):
    prior = 1.0
    last = 0
    for year, w in f.groupby(f.index // 10000):
        yield dict(tag=tag, year=year, **summary(w, prior, last))
        prior = w.nav.iloc[-1]
        last = w.index[-1]
    yield dict(tag=tag, year=0, **summary(f))


def ledger(design, f, s=MAIN):
    """对每笔成交核查 T+1、连续单仓、成交严格穿价、最近 12 笔和最终净值。"""
    b, r, k = design[1]
    tr = transactions(b, s, r)
    j = b.days.searchsorted(tr.signal)
    names = master()["names"]
    tr["name"] = [name_at(names, c, t) for c, t in zip(tr.code, tr.signal)]
    first = f.loc[tr.buy]
    last = f.loc[tr.sell]
    np.testing.assert_array_equal(b.days[j + 1], tr.buy)
    np.testing.assert_array_equal(first.sid, last.sid)
    assert (tr.buy.to_numpy()[1:] > tr.sell.to_numpy()[:-1]).all()
    assert (tr.sell > tr.buy).all() and (tr.stock.gt(1e-11).sum() == f.win.sum())
    assert (f.held * f.order).sum() == 0 and not ((f.sold > 0) & (f.bought > 0)).any()
    tr["bid"] = first.bid1.to_numpy().astype(int)
    tr["paid"] = first.px1.to_numpy().astype(int)
    tr["ask"] = last.ask.to_numpy().astype(int)
    tr["exit_price"] = last.sold_fen.to_numpy().astype(int)
    tr["multiplier"] = k[j]
    tr["clock"] = 0
    tr["recent"] = np.nan
    tr["base"] = 0.5
    tr["days_to_sale"] = b.days.searchsorted(tr.sell) - j - 1
    tr["extra_days"] = last.late.to_numpy().astype(int)
    from research.regime_v4_20261219.engine import quote

    buffers = [[], []]
    for i, row in enumerate(tr.itertuples()):
        t = int(j[i])
        sid = int(b.p[t, 0])
        buy = quote(b.x.bars, sid, 1, row.buy)
        sell = quote(b.x.bars, sid, int(row.days_to_sale + 1), row.sell)
        target = min(
            (int(buy[0]) * (10000 + int(b.p[t, 1])) - 1) // 10000, int(buy[5]) - 1
        )
        assert (
            row.bid == target and 0 < buy[3] < row.bid and buy[6] <= row.paid <= row.bid
        )
        assert sell[2] > row.ask and sell[6] <= row.ask <= row.exit_price <= sell[5]
        assert row.days_to_sale >= 1 and row.signal < row.buy < row.sell
        hist = buffers[row.leg]
        base = 0.5
        tr.loc[i, "clock"] = len(hist)
        if len(hist) >= 12:
            gross = np.prod(1.0 + np.array(hist[-12:]))
            tr.loc[i, "recent"] = gross - 1
            if gross < 1.0 - 1e-11:
                base = 0.25
        tr.loc[i, "base"] = base
        assert np.isclose(row.reserved, base * row.multiplier, atol=1e-11, rtol=0)
        hist.append(row.stock)
    np.testing.assert_allclose((1 + tr.account).prod(), f.nav.iloc[-1], rtol=1e-11)
    return tr


def verify_frozen(annual, keys):
    old = pd.read_csv(FROZEN / "annual.csv")
    full = pd.read_csv(FROZEN / "summary.csv")
    fields = ["w", "n", "win", "gain", "dd"]
    for y in sorted(annual.year.unique()):
        o = old[old.year.eq(y)] if y else full
        o = o[o.start.eq(MAIN) & o["mode"].eq("matched")].set_index("tag")
        a = annual[annual.year.eq(y)].set_index("tag")
        np.testing.assert_allclose(
            a.loc[keys, fields], o.loc[keys, fields], rtol=1e-9, atol=1e-10
        )


def compare(a, q, z, tags):
    rows = []
    orders = []
    audit = []
    trades = {}
    nav = {}
    for tag in tags:
        variant_ = q[tag]
        f, _, extra = checked(variant_[0], MAIN, variant_[1], "matched", True)
        risk = diagnostics(f)
        audit.append(dict(tag=tag, **risk, **extra))
        nav[tag] = f.nav
        tr = ledger(variant_, f)
        tr.insert(0, "tag", tag)
        trades[tag] = tr
        rows += list(split(f, tag))
        # 以 T 收盘结算后尚无持仓为准。不能把仍在持仓的信号计为跳过的可成交订单。
        fi = f.index
        at = a.days.searchsorted(fi)
        fresh = a.p[at, 0] != 0
        flag = z.loc[fi, "all_hi"]
        pot = np.flatnonzero(fresh & flag.to_numpy())
        filled = f.bought.shift(-1, fill_value=0)
        for i in pot:
            orders.append(
                dict(
                    tag=tag,
                    day=fi[i],
                    code=a.x.stocks[int(abs(a.p[at[i], 0]))],
                    leg=int(a.p[at[i], 0] < 0),
                    ma5=z.at[fi[i], "ma5"],
                    old5=z.at[fi[i], "old5"],
                    flat=f.held.iat[i] == 0,
                    issued=f.order.iat[i] > 0,
                    filled=filled.iat[i] > 0,
                )
            )
    ann = pd.DataFrame(rows)
    verify_frozen(ann, [k for k in tags if k in CORE])
    return trades, dict(
        annual=ann,
        nav=pd.DataFrame(nav).reset_index(),
        audit=pd.DataFrame(audit),
        orders=pd.DataFrame(orders),
        trades=pd.concat(trades.values(), ignore_index=True),
    )


def known_high(z, a):
    """2017–2019 用原价重算满 60 日板高。2019-11-28 起使用完整的逐股原件。"""
    mix = z.older_top.fillna(z.price_old)
    assert mix.notna().all() and np.array_equal(z.index, a.days)
    return high(mix).to_numpy()
