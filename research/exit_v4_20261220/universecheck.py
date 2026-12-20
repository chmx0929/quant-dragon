"""逐证券日验证 940 个标签的报价。对 137 个报告账户重新做同口径无开盘代理与宽风险反证。"""

import json
from hashlib import sha256

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import metrics

from . import engine as e
from . import (
    finalbook as fb,
)
from . import (
    jointcheck,
    local_extra,
    local_universe,
    roll,
    source,
    suite,
)
from . import (
    publication as pub,
)

SHA = "3e11bfad20fbbed83411ba338c8298ec645ed7635a97ac4baf174f6fbb551893"


def audit(env, masks):
    raw = source.load()
    quotes = raw["quotes"]
    for path, pin in [(local_extra.FILE, jointcheck.SHA), (local_universe.FILE, SHA)]:
        extra = path.read_bytes().replace(b"\r\n", b"\n")
        assert sha256(extra).hexdigest() == pin
        quotes.extend(json.loads(extra))
    tickets = fb.gather("orders")
    assert len(tickets) == 245588 and tickets.tag.nunique() == 940
    keys = ["day", "symbol"]
    use = tickets[tickets.tag.isin(pub.AUDIT)]
    z = (
        tickets[[*keys, "ref", "open", "high", "low", "upper", "floor"]]
        .drop_duplicates()
        .set_index(keys, verify_integrity=True)
    )
    counts = tickets.groupby(keys).size()
    subset = use.groupby(keys).size()
    assert len(subset) == 492 and len(use) == 34062
    t = env.t
    codes = {name: i for i, name in enumerate(env.a.names)}
    rows = []
    for day, sym, halt, bounds, daily, adj in quotes:
        c = codes[sym]
        i = t.day.searchsorted(day)
        v = t.bars[i, c]
        assert t.day[i] == day and not halt and not v[14]
        np.testing.assert_array_equal(
            v[[0, 1, 2, 3, 5, 6]], z.loc[(day, sym), :].to_numpy()
        )
        assert abs(v[0] * 1.1 - v[5]) <= 0.50001 and abs(v[0] * 0.9 - v[6]) <= 0.50001
        if bounds:
            np.testing.assert_array_equal(v[5:7], bounds)
        if daily:
            np.testing.assert_array_equal(v[:5], daily)
        assert adj is not None
        np.testing.assert_allclose(v[7], adj, atol=1e-8, rtol=1e-8)
        rows.append(
            dict(
                day=day,
                symbol=sym,
                st=int(v[14]),
                halt=int(halt),
                orders=counts.at[(day, sym)],
                reported=subset.get((day, sym), 0),
                bounds=int(bool(bounds)),
                ohlc=int(bool(daily)),
                factor=adj,
            )
        )
    checked = pd.DataFrame(rows)
    assert len(z) == len(checked) == 820 and not checked.duplicated(keys).any()
    openbook = tickets[tickets.opening & tickets.px.gt(0)]
    actual = openbook[[*keys, "direct", "open"]].drop_duplicates()
    assert len(actual) == 582 and not actual.duplicated(keys).any()
    assert (actual.direct == (actual.day >= 20250116)).all()
    prices = {(r[0], r[1]): r[2] for r in raw["auction"]}
    proof = []
    for a in actual.itertuples():
        i = t.day.searchsorted(a.day)
        c = codes[a.symbol]
        assert abs(a.open * 0.01 - prices[a.day, a.symbol]) <= 0.0051
        proof.append(
            dict(
                day=a.day,
                symbol=a.symbol,
                direct=a.direct,
                volume=masks["volume"][i, c],
                flat=masks["flat"][i, c],
            )
        )
    marks = pd.DataFrame(proof)
    used = openbook.merge(marks, on=keys + ["direct"], how="left", validate="m:1")
    assert not used.volume.isna().any()
    detail = []
    for scope, tags in (
        ("original", pub.TESTED),
        ("full", pub.AUDIT),
        ("archive", None),
    ):
        group = used if tags is None else used[used.tag.isin(tags)]
        for new, g in group.drop_duplicates(keys).groupby("direct"):
            detail.append(
                dict(
                    scope=scope,
                    direct=new,
                    count=len(g),
                    volume=int(g.volume.sum()),
                    flat=int(g.flat.sum()),
                )
            )
    return dict(
        checks=checked.sort_values(keys),
        openings=marks.sort_values(keys),
        coverage=pd.DataFrame(detail),
    )


def run(env):
    roll.attach(env)
    flags, _, _, masks = source.verify(env)
    data = audit(env, masks)
    veto = flags.buy[
        (flags.case + flags.review + flags.unlock + flags.hits) > 0
    ].to_numpy()
    assert len(veto) == 15
    rows = []
    for est, scope, mode in (
        ("archive", "wide", "matched"),
        ("volume", "clean", "matched"),
        ("flat", "clean", "matched"),
        ("none", "clean", "matched"),
        ("none", "wide", "fiveKnown"),
    ):
        other = env if est == "archive" else source.narrow(env, masks[est])
        reject = veto if scope == "wide" else veto[:0]
        event = e.blank(other.t)
        event[other.t.day.searchsorted(reject), 0] = -1
        for tag in pub.AUDIT:
            g = other.view(tag, mode=mode, ev=event)
            assert not g.loc[reject, "bought"].any()
            rows.append(
                dict(tag=tag, mode=mode, scope=scope, source=est, **metrics.measure(g))
            )
    data["evidence"] = pd.DataFrame(rows)
    prev = pd.concat(
        [
            suite.table("results", "source"),
            suite.table("source", "jointcheck").query("year==0"),
        ]
    )
    match = prev.merge(
        data["evidence"], on=["tag", "mode", "source", "scope"], validate="1:1"
    )
    assert len(match) == 625
    for k in ("gain", "win", "dd", "sharpe", "n"):
        np.testing.assert_allclose(
            match[k + "_x"], match[k + "_y"], atol=1e-9, rtol=1e-9
        )
    return data, set()
