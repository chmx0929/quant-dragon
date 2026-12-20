"""交叉检查本地证据，并把风险标题与成交估值分别作为单向压力。"""

from __future__ import annotations

import json
from dataclasses import replace
from hashlib import sha256

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import metrics

from . import (
    design as d,
)
from . import (
    engine as e,
)
from . import (
    extended as ext,
)
from . import (
    funds,
    local,
    suite,
)
from . import (
    publication as pub,
)

SHA = "686ae9bd0dbd81ffe7922373af6904b5fb86a2a676a88e3449cde1d999420b96"


def load():
    d.verify("SOURCE_PLAN.md", local.PIN)
    raw = local.FILE.read_bytes().replace(b"\r\n", b"\n")
    assert sha256(raw).hexdigest() == SHA
    return json.loads(raw)


def verify(env):
    t = env.t
    ids = {name: i for i, name in enumerate(env.a.names)}
    block = load()
    signals = np.flatnonzero((t.code >= 0) & (t.day >= d.b.G) & (t.day < t.day[-1]))
    assert len(signals) == len(block["alerts"]) == 134
    flags = []
    for i, a in zip(signals, block["alerts"], strict=True):
        assert (a["day"], a["buy"], ids[a["symbol"]]) == (
            t.day[i],
            t.day[i + 1],
            t.code[i],
        )
        dates = [row[0] for row in a["titles"]]
        assert not dates or max(dates) <= a["buy"]
        assert all(ann <= a["buy"] for ann, due in a["announced"])
        hits = [row for row in a["announced"] if a["day"] < row[1] <= a["stop"]]
        assert sorted(hits) == sorted(a["hits"])
        case, review, other = [
            sum(row[1] == typ for row in a["titles"])
            for typ in ("case", "review", "unlock")
        ]
        flags.append(
            dict(
                signal=a["day"],
                symbol=a["symbol"],
                buy=a["buy"],
                stop=a["stop"],
                case=case,
                review=review,
                unlock=other,
                first=min(dates, default=0),
                last=max(dates, default=0),
                known=len(a["announced"]),
                prior=a["prior"],
                hits=len(hits),
            )
        )
    flags = pd.DataFrame(flags)
    assert flags.hits.sum() == 0
    old = ext.gather("orders", pub.TESTED)
    index = (
        old[["day", "symbol", "ref", "open", "high", "low", "upper", "floor"]]
        .drop_duplicates()
        .set_index(["day", "symbol"], verify_integrity=True)
    )
    assert len(index) == len(block["quotes"]) == 462
    stamps = []
    for day, sym, halt, bounds, prices, factor in block["quotes"]:
        row = t.bars[t.day.searchsorted(day), ids[sym]]
        np.testing.assert_array_equal(
            row[[0, 1, 2, 3, 5, 6]], index.loc[(day, sym)].values
        )
        if bounds:
            np.testing.assert_array_equal(row[5:7], bounds)
        if prices:
            np.testing.assert_array_equal(row[:5], prices)
        if factor is not None:
            np.testing.assert_allclose(row[7], factor, atol=1e-8, rtol=1e-8)
        assert not halt and row[14] == 0
        assert (
            abs(row[0] * 1.1 - row[5]) <= 0.50001
            and abs(row[0] * 0.9 - row[6]) <= 0.50001
        )
        stamps.append(
            dict(
                day=day,
                symbol=sym,
                suspended=int(halt),
                st=int(row[14]),
                bounds=int(bool(bounds)),
                prices=int(bool(prices)),
                factor=int(factor is not None),
            )
        )
    # 旧缓存的 OHLC 结构只做旁证。不能替代 stk_auction 原始记录，也不能增加可用日期。
    table = []
    allowed = {k: np.zeros(t.bars.shape[:2], bool) for k in ("volume", "flat", "none")}
    for day, sym, op, hi, lo, close, vol, amt in block["auction"]:
        i = t.day.searchsorted(day)
        c = ids[sym]
        row = t.bars[i, c]
        same = abs(op - row[1] * 0.01) <= 0.0051
        matched = bool(
            same
            and vol > 0
            and amt > 0
            and op > 0
            and abs(amt / vol - op) <= max(0.011, 0.001 * op)
        )
        fixed = matched and hi == op and lo == op and close == op
        allowed["volume"][i, c] = matched
        allowed["flat"][i, c] = fixed
        table.append(
            dict(
                day=day,
                symbol=sym,
                same=int(same),
                matched=int(matched),
                flat=int(fixed),
            )
        )
    actual = old[old.opening & old.px.gt(0)].drop_duplicates(["day", "symbol"])
    a = actual[["day", "symbol", "direct", "open"]].merge(
        pd.DataFrame(table), on=["day", "symbol"], validate="1:1", how="left"
    )
    assert a.same.eq(1).all()
    assert ((a.day >= 20250116) == a.direct).all()
    # 真实生产的价格匹配函数仅用来校验测试端阈值。这里的数据来源不作身份转换。
    from online.a21337.prints import matched as online_match

    frame = pd.DataFrame(
        block["auction"], columns="day symbol price high low close vol amount".split()
    )
    raw = frame.assign(
        open=[
            t.bars[t.day.searchsorted(r.day), ids[r.symbol], 1] / 100
            for r in frame.itertuples()
        ]
    )
    got = online_match(raw, frame)
    np.testing.assert_array_equal(got, np.flatnonzero(pd.DataFrame(table).matched))
    return flags, pd.DataFrame(stamps), a.sort_values(["day", "symbol"]), allowed


def narrow(env, mask):
    v = env.t.bars.copy()
    v[:, :, 12] *= mask
    other = replace(
        env,
        t=env.t._replace(bars=v),
        a=replace(env.a, tape=env.a.tape._replace(bars=v)),
    )
    other.policy = env.policy
    other.tr = env.tr
    return other


def run(env):
    funds.attach(env)
    a, quotes, proof, masks = verify(env)
    tests = {
        "clean": a.hits > 0,
        "case": a.case > 0,
        "review": (a.case + a.review) > 0,
        "title": a.unlock > 0,
        "wide": (a.case + a.review + a.unlock + a.hits) > 0,
    }
    assert [int(v.sum()) for v in tests.values()] == [0, 6, 12, 3, 15]
    records = []
    summary = []
    seen = ext.overview()
    adverse = suite.table("scenes", "challenge")
    ref = adverse[adverse["mode"] == "adverse"].set_index("tag")
    tags = pub.TESTED

    def evaluate(other, est, scope, mode):
        block = tests[scope]
        days = a.buy[block].to_numpy()
        event = e.blank(other.t)
        event[other.t.day.searchsorted(days), 0] = -1
        for tag in tags:
            g = other.view(tag, mode=mode, ev=event)
            assert not g.loc[days, "bought"].any()
            if scope == "clean" and est == "archive" and mode == "matched":
                np.testing.assert_allclose(
                    g.nav.iloc[-1] - 1, seen.at[tag, "gain"], atol=1e-9
                )
            if (
                scope == "clean"
                and est == "none"
                and mode == "matched"
                and tag in ref.index
            ):
                np.testing.assert_allclose(
                    g.nav.iloc[-1] - 1, ref.at[tag, "gain"], atol=1e-9
                )
            for row in metrics.years(g):
                data = dict(
                    tag=tag, scope=scope, source=est, mode=mode, veto=len(days), **row
                )
                records.append(data)
                if row["year"] == 0:
                    summary.append(data)

    for scope in tests:
        for mode in ("matched", "direct", "joint", "late"):
            evaluate(env, "archive", scope, mode)
    for label, mask in masks.items():
        other = narrow(env, mask)
        for scope in ("clean", "wide"):
            for mode in ("matched", "fiveKnown"):
                evaluate(other, label, scope, mode)
    return dict(
        alerts=a,
        checks=quotes,
        opening=proof,
        annual=pd.DataFrame(records),
        results=pd.DataFrame(summary),
    ), {"annual", "results"}
