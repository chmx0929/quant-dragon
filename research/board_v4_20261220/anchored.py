"""历年年初按已知整段记录选固定变体，不回看未来。候选集本身已用过历史，因此仍是反证。"""

from __future__ import annotations

import itertools
from copy import copy

import numpy as np
import pandas as pd

from research.auction_v4_20261219.config import filehash
from research.auction_v4_20261219.study import cooling
from research.regime_v4_20261219.inputs import Quotes

from .accounts import MAIN, ROOT, H, V, X, Y, brief, daily, split, variant
from .smooth import AVG, HALF, LIST

PIN = "acd76a291ec64ea792c95ee86d4e5b07b59575d8fdcd5023bdfd4cfaa67da85a"


def short(design, stop):
    b, r, k = design[1]
    h = copy(b)
    h.days = b.days[:stop]
    h.p = b.p[:stop].copy()
    h.cool = b.cool[:stop]
    h.calm = b.calm[:stop]
    h.x = copy(b.x)
    h.x.days = h.days
    h.x.frame = b.x.frame.iloc[:stop]
    u = b.x.bars
    h.x.bars = Quotes(u.values[:stop], u.index, u.sessions[:stop])
    return design[0], (h, r, k[:stop])


def prefix(a, q):
    """对已给定的入场计划和市场开关截断逐日验证，另用 clock_check 从截面前向生成二者。"""
    rows = []
    for label, mode in itertools.product(
        (V, H, X, Y, HALF, AVG), ("matched", "direct")
    ):
        b, r, _ = q[label][1]
        begin = a.days.searchsorted(MAIN)
        full = b.run(MAIN, r, mode)
        n = 0
        error = 0.0
        for t in range(begin, len(a.days)):
            partial = short(q[label], t + 1)[1][0].run(MAIN, r, mode)
            n += len(partial)
            if not np.array_equal(partial, full[: len(partial)]):
                err = np.max(abs(partial - full[: len(partial)]))
                assert err < 1e-10
                error = max(error, err)
        rows.append(dict(tag=label, mode=mode, prefixes=len(full), rows=n, error=error))
    return pd.DataFrame(rows)


def train(a, q):
    assert filehash(ROOT / "FOLLOWUP.md") == PIN
    selections = []
    annual = []
    for left, right in [("matched", "direct"), ("open", "adverse")]:
        years = {}
        for y in range(2022, 2027):
            end = a.days.searchsorted(y * 10000 + 101)
            cuts = {key: short(q[key], end) for key in LIST}
            losses = {}
            data = {}
            for tag, design in cuts.items():
                data[tag] = {m: brief(design, 20170101, m) for m in (left, right)}
                losses[tag] = min(v["score"] for v in data[tag].values())
            winner = max(losses, key=losses.get)
            years[y] = winner
            for tag in LIST:
                selections.append(
                    dict(
                        year=y,
                        cutoff=a.days[end - 1],
                        tag=tag,
                        selected=tag == winner,
                        main=left,
                        stress=right,
                        primary_score=data[tag][left]["score"],
                        stress_score=data[tag][right]["score"],
                        min_score=losses[tag],
                    )
                )
        # 两组区间都未发生换法。若输入改变，应在真实发生切换的情况下另作交易归属核查。
        assert len(set(years.values())) == 1, years
        chosen = years[2022]
        for tag in (*LIST, "annual_choice"):
            for mode in (left, right):
                item = chosen if tag == "annual_choice" else tag
                f = daily(q[item], 20220101, mode)
                annual.extend(
                    dict(training=left, mode=mode, selected=chosen, **v)
                    for v in split(f, tag)
                )
    return dict(training=pd.DataFrame(selections), walk=pd.DataFrame(annual))


def warmup(a, q, z):
    """旧段按价格，2020 年起按逐股事件。复现全部 60 日预热和替代来源的影响。"""
    start = a.days.searchsorted(MAIN)
    first = a.days[start - 60]
    assert np.array_equal(
        z.loc[first:20191231, "count"], z.loc[first:20191231, "price_count"]
    )
    full = z["count"]
    rows = []
    for key, count in [
        ("archive", full),
        ("events", z.hits.fillna(full)),
        ("prices_through_2021", z.price_count.fillna(full)),
        ("mature_events", z.older_hits.fillna(full)),
    ]:
        flag = cooling(count)
        mask = flag != a.cool
        changed = mask & (a.days >= MAIN)
        trial = variant(a, q[H], discount=50 * flag, skip=z.all_hi.to_numpy())
        f = daily(trial)
        rows.append(
            dict(
                series=key,
                warm_from=first,
                warm_diff=(count.ne(full) & (a.days < MAIN) & (a.days >= first)).sum(),
                count_diff=(count.ne(full) & (a.days >= MAIN)).sum(),
                flag_diff=changed.sum(),
                signal_diff=(changed & (a.p[:, 0] != 0)).sum(),
                order_diff=(changed[start:] & (f.order.to_numpy() > 0)).sum(),
                **brief(trial),
            )
        )
        if key == "events":
            assert not changed.any()
    return pd.DataFrame(rows)
