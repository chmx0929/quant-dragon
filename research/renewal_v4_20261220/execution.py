"""按原始竞价价量、整分限价和分钟区间复核。延迟和降价只作为情景，不放回原始信号。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from research.exit_v4_20261220 import evidence
from research.rotation_v4_20261220 import (
    auctionproof,
    stress,
)
from research.rotation_v4_20261220 import (
    footprint as fp,
)
from research.rotation_v4_20261220 import (
    ledger as book,
)

from . import catalog, inputs
from . import common as c
from .inputs import DIRECT, FIRST


def proof(data, raw, quotes, g, t):
    orders = t["orders"]
    a = fp.stamp(orders, raw)
    a["depth"] = orders.depth
    a["trigger"] = orders.decided
    a["limit_down"] = orders.floor
    a["high"] = orders.high
    a["low"] = orders.low
    a["open"] = orders.open
    a["support"] = orders.support
    a["due"] = orders.due
    a["touch"] = (
        (a.quote > 0)
        & (a.px == 0)
        & (
            ((a.side == "buy") & (a.low == a.quote))
            | ((a.side == "sell") & (a.high == a.quote))
        )
    )
    a["frozen"] = (a.limit_down > 0) & (a.high == a.limit_down)
    assert not ((a.side == "sell") & a.frozen & (a.px > 0)).any()
    a["age"] = orders.age
    assert not ((a.side == "sell") & ((a.age < 2) | (a.day <= a.trigger))).any()
    a = a.merge(
        quotes[
            [
                "day",
                "symbol",
                "price",
                "vol",
                "amount",
                "mean",
                "error",
                "volume",
                "flat",
                "prior",
            ]
        ],
        on=["day", "symbol"],
        how="left",
        validate="many_to_one",
    )
    opened = a[a.opening]
    assert (
        opened.direct.all()
        and opened.volume.eq(True).all()
        and opened.prior.eq(True).all()
    )
    assert (abs(opened.price * 100 - opened.px) <= 0.51).all()
    a["evidence"] = np.select(
        [a.opening, a.px > 0, a.touch, a.frozen],
        ["auction", "minute", "touch", "sealed_down"],
        "none",
    )
    filled = a[a.px > 0]
    slots = filled.drop_duplicates(["day", "symbol", "side", "quote", "px"])
    by_day = (
        filled[filled.side == "buy"]
        .groupby(["day", "symbol"])
        .direct.agg(["sum", "size"])
    )
    summary = dict(
        attempted=len(a),
        tickets=len(filled),
        auction=int(filled.direct.sum()),
        intraday=int((~filled.direct).sum()),
        direct_buys=int((filled.direct & (filled.side == "buy")).sum()),
        direct_sells=int((filled.direct & (filled.side == "sell")).sum()),
        entries=len(by_day),
        all_direct=(by_day["sum"] == by_day["size"]).sum(),
        partly_direct=((by_day["sum"] > 0) & (by_day["sum"] < by_day["size"])).sum(),
        zero_direct=(by_day["sum"] == 0).sum(),
        merged=len(slots),
        merged_open=slots.direct.sum(),
        merged_intraday=(~slots.direct).sum(),
        merged_touch=a.touch.sum(),
        thin=int(((~filled.direct) & (filled.depth < 5)).sum()),
        pm=int((filled.cross > 1130).sum()),
        incompatible=int((filled.gap > 0).sum()),
        post_gap=int(((filled.gap > 0) & (filled.day >= DIRECT)).sum()),
        max_gap=filled.gap.max(),
        sealed=int(((a.side == "sell") & a.frozen).sum()),
        rejected_buys=int(((a.side == "buy") & (a.px == 0)).sum()),
        denied_sales=int(((a.side == "sell") & (a.px == 0)).sum()),
    )
    acct = book.resource(data.t, data.names, raw)
    parts = evidence.pieces(SimpleNamespace(a=acct, t=data.t), g, t["marks"], orders)
    z = fp.minute_path(data.t, raw, g, parts, False)
    path = fp.minute_path(data.t, raw, g, parts, True)
    cross = book.intraday(data, raw, g, t)
    assert cross["no_minute"] == 0
    np.testing.assert_allclose(
        [z.minute.max(), z.adverse.max()],
        [cross["minute_dd"], cross["worst_dd"]],
        rtol=0,
        atol=1e-8,
    )
    np.testing.assert_allclose(z.end, path.end, rtol=0, atol=1e-8)
    summary.update(
        days=len(g),
        held_days=len(path),
        dd=g.dd.max(),
        minute=path.minute.max(),
        adverse=path.adverse.max(),
        worst_day=path.loc[path.adverse.idxmax(), "day"],
        max_gross=path.gross.max(),
        min_cash=path.remain.min(),
        first_minute=z.minute.max(),
        first_adverse=z.adverse.max(),
        no_minute=cross["no_minute"],
    )
    return summary, a, path


def run(data, raw):
    inputs.check()
    src = c.strict(data)
    plans = {**c.base(data), **catalog.read()}
    out = c.collection()
    quotes = auctionproof.quotes(data)[0]
    out["alarms"].append(stress.alerts(src))
    for b, name in ((FIRST, "strict"), (DIRECT, "recent")):
        for tag, p in plans.items():
            stat, g, h = c.details(src, tag, p, raw, b)
            view, q, path = proof(src, raw, quotes, g, h)
            assert abs(view["dd"] - stat.dd) < 1.0e-9
            key = dict(tag=tag, sample=name)
            out["evidence"].append(q.assign(**key))
            out["risk"].append(path.assign(**key))
            out["proof"].append(dict(**key, **view))
        print("分钟", name, flush=True)
    return c.join(out)
