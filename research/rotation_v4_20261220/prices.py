"""只读本机第二份缓存。缺历史行情的记录保留缺口，不能用新的证据扩充历史信号。"""

from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pandas as pd

from research.exit_v4_20261220 import local, local_extra, local_universe, source

from . import catalog, storage, stress
from . import engine as e
from .inputs import DIRECT


def extract():
    base, q, _ = local.sample()
    orders = storage.get("evidence", "orders")
    book = (
        orders["day symbol ref open high low close upper floor st".split()]
        .drop_duplicates()
        .sort_values(["day", "symbol"])
    )
    assert not book.duplicated(["day", "symbol"]).any()
    current = local.alerts(q)
    block = source.load()
    assert json.loads(json.dumps(current)) == block["alerts"]
    auction, rows = local.quotescan(base, q.iloc[:0], book)
    assert all(x in block["auction"] for x in auction)
    return rows, orders, block


def coverage(rows, data):
    keys = {k: i for i, k in enumerate(data.names)}
    block = source.load()
    known = {}
    for group in (
        block["quotes"],
        json.loads(local_extra.FILE.read_bytes()),
        json.loads(local_universe.FILE.read_bytes()),
    ):
        for x in group:
            known[tuple(x[:2])] = x
    items = []
    for row in rows:
        day, sym, halt, bounds, ticks, factor = row
        old = known.get((day, sym))
        if old:
            assert old == row
        p = data.t.bars[data.lo(day), keys[sym]]
        if bounds:
            np.testing.assert_array_equal(p[5:7], bounds)
        if ticks:
            np.testing.assert_array_equal(p[:5], ticks)
        if factor is not None:
            np.testing.assert_allclose(p[7], factor, atol=1e-8, rtol=1e-8)
        assert not halt and p[14] == 0
        assert abs(p[0] * 1.1 - p[5]) <= 0.50001 and abs(p[0] * 0.9 - p[6]) <= 0.50001
        items.append(
            dict(
                day=day,
                symbol=sym,
                already=int(bool(old)),
                st=int(p[14]),
                suspended=int(halt),
                bounds=int(bool(bounds)),
                daily=int(bool(ticks)),
                factor=int(factor is not None),
                source=local.digest(row),
            )
        )
    return pd.DataFrame(items)


def checks(data, orders, block):
    from online.a21337.prints import matched

    ids = {k: i for i, k in enumerate(data.names)}
    book = block["auction"]
    c = np.array([ids[row[1]] for row in book])
    i = data.days.searchsorted([row[0] for row in book])
    frame = pd.DataFrame(
        book, columns="day symbol price high low close vol amount".split()
    )
    raw = frame.assign(open=data.t.bars[i, c, 1] * 0.01)
    allowed = np.zeros(len(frame), bool)
    allowed[matched(raw, frame)] = True
    same = (frame.price - raw.open).abs() <= 0.0051
    flat = (
        (frame.price == frame.high)
        & (frame.price == frame.low)
        & (frame.price == frame.close)
    )
    proof = frame[["day", "symbol"]].assign(
        same=same, volume=allowed, flat=flat & allowed
    )
    f = orders[orders.opening & (orders.px > 0)]
    x = f.merge(proof, on=["day", "symbol"], how="left", validate="m:1")
    assert (x.direct == (x.day >= DIRECT)).all()
    flags = (
        x.groupby(["tag", "mode"])
        .agg(
            n=("day", "size"),
            direct=("direct", "sum"),
            same=("same", "sum"),
            extra=("volume", "sum"),
            flat=("flat", "sum"),
        )
        .reset_index()
    )
    plans = catalog.from_archive(catalog.DEEP)
    summary = []
    # 独立旁证只能压低开盘优势，不添加一条原来缺失的开盘成交记录。
    for kind in ("archive", "same", "volume", "flat", "none"):
        bars = data.t.bars.copy()
        if kind != "archive":
            side = np.zeros(bars.shape[:2], bool)
            if kind != "none":
                side[i, c] = proof[kind]
            bars[:, :, 12] *= side
        now = replace(data, feed=data.feed._replace(t=data.t._replace(bars=bars)))
        alerts = stress.alerts(data)
        refusal = alerts.case + alerts.review + alerts.unlock > 0
        for mask in (False, True):
            ev = e.faults(data.t)
            if mask:
                ev[data.days.searchsorted(alerts.buy[refusal]), 0] = -1
            for tag, p in plans.items():
                z = e.run(now, p, shock=ev)[0]
                summary.append(
                    dict(tag=tag, kind=kind, refusal=mask, **z[stress.CUT].to_dict())
                )
    table = pd.DataFrame(summary)
    for kind, scene in (("archive", "matched"), ("none", "adverse")):
        z = table[(table.kind == kind) & ~table.refusal].set_index("tag")
        ref = storage.get("catalog", "scenarios")
        a = ref[ref["mode"] == scene].set_index("tag").loc[z.index]
        np.testing.assert_allclose(z[stress.CUT], a[stress.CUT], atol=1e-9)
    return flags, table


def run(data):
    rows, x, block = extract()
    v = coverage(rows, data)
    proof, price = checks(data, x, block)
    pairs = (
        x[["day", "symbol", "tag", "mode"]]
        .drop_duplicates()
        .merge(v, on=["day", "symbol"], validate="m:1")
    )
    summary = (
        pairs.groupby(["tag", "mode"])
        .agg(
            days=("day", "size"),
            bounds=("bounds", "sum"),
            daily=("daily", "sum"),
            factor=("factor", "sum"),
            st=("st", "sum"),
            halt=("suspended", "sum"),
        )
        .reset_index()
    )
    return dict(supplement=v, openings=proof, checks=summary, conditions=price)
