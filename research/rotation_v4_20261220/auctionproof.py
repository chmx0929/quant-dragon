"""把第二份价量缓存用作限制。线上实际收盘任务的竞价价量原件不能由该缓存代替。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from online.a21337.prints import matched
from research.exit_v4_20261220 import accounts, source

from . import engine as e
from . import graded, inputs, integrity, ledger, oracle, storage, stress
from . import publication as pub
from . import rules as r


def policies(data):
    mapping = {}
    for section in ("catalog", "challenge", "frontier"):
        x = storage.get(section, "policy")
        q = r.decode(x[x.tag.isin(pub.LABELS)])
        assert not (set(q) & set(mapping))
        mapping.update(q)
    mapping.update(graded.models(data))
    assert set(mapping) == set(pub.LABELS)
    return {k: mapping[k] for k in pub.LABELS}


def quotes(data):
    a = pd.DataFrame(
        source.load()["auction"], columns="day symbol price hi lo cl vol amount".split()
    )
    assert not a.duplicated(["day", "symbol"]).any()
    day = data.days.searchsorted(a.day.values)
    codes = {s: i for i, s in enumerate(data.names)}
    code = np.array([codes[s] for s in a.symbol])
    np.testing.assert_array_equal(data.days[day], a.day)
    a["open"] = data.t.bars[day, code, 1] * 0.01
    a["mean"] = a.amount / a.vol
    a["error"] = (a["mean"] - a.price).abs()
    a["limit"] = np.maximum(0.011, a.price * 0.001)
    a["same"] = (a.price - a.open).abs() <= 0.0051
    a["volume"] = False
    a.loc[matched(a, a), "volume"] = True
    test = a.same & (a.vol > 0) & (a.amount > 0) & (a.price > 0) & (a.error <= a.limit)
    assert a.volume.equals(test)
    a["flat"] = a.volume & (a.hi == a.price) & (a.lo == a.price) & (a.cl == a.price)
    a["prior"] = data.t.bars[day, code, 12] > 0
    # 只有原账支持开盘，第二份记录通过，才保留开盘改善。
    block = {}
    for k in ("volume", "flat", "none"):
        bars = data.t.bars.copy()
        bars[:, :, 12] = 0
        if k != "none":
            bars[day, code, 12] = (a.prior & a[k]).astype(np.int8)
        assert (bars[:, :, 12] <= data.t.bars[:, :, 12]).all()
        block[k] = replace(data, feed=data.feed._replace(t=data.t._replace(bars=bars)))
    return a, block


def run(data, raw):
    models = policies(data)
    a, blocks = quotes(data)
    orders = pub.chosen("orders")
    booked = orders[orders.opening & (orders.px > 0)].merge(
        a, on=["day", "symbol"], how="left", validate="m:1", suffixes=("", "_other")
    )
    assert booked.same.all() and booked.volume.notna().all()
    gap = booked[~booked.volume].copy()
    over = (
        booked.groupby(["tag", "direct"])
        .agg(count=("day", "size"), volume=("volume", "sum"), flat=("flat", "sum"))
        .reset_index()
    )
    veto = next(x for k, m, x in stress.events(data) if k == "headlines")
    rows = []
    checked = []
    smaller = []
    fresh = []
    scans = []
    actual = []
    risk = []
    original = pub.combined("scenarios").set_index(["tag", "mode"])
    tests = [
        ("volume", "matched"),
        ("volume", "direct"),
        ("volume", "joint"),
        ("volume", "joint_late"),
        ("flat", "matched"),
        ("flat", "direct"),
        ("none", "matched"),
    ]
    for name, p in models.items():
        for kind, mode in tests:
            src = blocks[kind]
            for flag in (False, True) if kind == "volume" else (False,):
                ev = veto if flag else None
                info = dict(tag=name, proof=kind, mode=mode, reject_titles=flag)
                sample = e.run(src, p, mode=mode, shock=ev)
                if kind == "none":
                    cmp = original.loc[name, "adverse"]
                    np.testing.assert_allclose(
                        cmp[e.FIELDS].to_numpy(float), sample[0].values, atol=1e-9
                    )
                if not flag and kind == "volume":
                    stat, g, tables = ledger.details(src, p, raw, mode=mode)
                    np.testing.assert_allclose(stat, sample[0], atol=1e-10)
                    if mode in ("matched", "direct"):
                        actual.append(tables["orders"].assign(**info))
                    risk.extend(
                        dict(**info, **row) for row in accounts.risk(g, verify=True)
                    )
                    if name in ("L35", "KK4", "v4") and mode in ("matched", "direct"):
                        scans.append(dict(**info, **integrity.prefix(src, p, mode)))
                else:
                    g = ledger.record(sample[1])
                checked.append(
                    dict(**info, **oracle.verify(src, p, raw, mode=mode, shock=ev))
                )
                rows.extend(
                    ledger.annual(name, g, proof=kind, mode=mode, reject_titles=flag)
                )
                smaller.append(dict(**info, **sample[0].to_dict()))
            if kind == "volume" and mode in ("direct", "joint_late"):
                yy = e.run(src, p, start=inputs.DIRECT, mode=mode)
                fresh.extend(
                    ledger.annual(name, ledger.record(yy[1]), proof=kind, mode=mode)
                )
                checked.append(
                    dict(
                        tag=name,
                        mode="recent_" + mode,
                        proof=kind,
                        reject_titles=False,
                        **oracle.verify(src, p, raw, start=inputs.DIRECT, mode=mode),
                    )
                )
        print("量价", name, flush=True)
    orders = pd.concat(actual, ignore_index=True)
    # 在不增加第二份开盘证据的约束下，所有开盘成交都须通过线上校验公式。
    use = orders[orders.opening].merge(
        a, on=["day", "symbol"], how="left", validate="m:1", suffixes=("", "_alt")
    )
    assert use.volume.notna().all() and use.volume.all()
    assert (use.loc[use["mode"] == "direct", "day"] >= inputs.DIRECT).all()
    return dict(
        coverage=over,
        gaps=gap,
        criteria=a,
        annual=pd.DataFrame(rows),
        checks=pd.DataFrame(checked),
        recent=pd.DataFrame(fresh),
        summary=pd.DataFrame(smaller),
        prefix=pd.DataFrame(scans),
        orders=orders,
        risk=pd.DataFrame(risk),
    )
