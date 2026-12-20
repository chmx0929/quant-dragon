"""用逐日涨停名单和日行情独立重算连板。复核值不改写旧报价或原始信号。"""

from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from research.regime_v4_20261219.evidence import limits
from research.regime_v4_20261219.panel import verify
from research.regime_v4_20261219.rawcheck import MASTER, OLD, Plain, parquet

MAIN = 20200101


def master():
    q = Plain(
        io.BytesIO(
            verify(
                MASTER,
                "84be74a11f37e81541a52c8162451b5ce7c827750041f8c14cabf76e83807827",
            ).read_bytes()
        )
    ).load()
    q["stocks"]["300114.SZ"] = q["stocks"]["302132.SZ"]
    return q


def name_at(names, code, day):
    """名称仅用于显示，用信号日当时的区间匹配。"""
    return next(
        (
            v
            for st, end, v in names.get(code, ())
            if st <= str(day) and (not end or str(day) <= end)
        ),
        "",
    )


def rows(day):
    def get(key):
        f = parquet(OLD / "source" / key / (day + ".parquet"))
        assert f.trade_date.eq(day).all() and f.ts_code.is_unique
        return f.set_index("ts_code")

    x = get("daily")
    top = get("stk_limit").up_limit.reindex(x.index)
    # 旧制首日可能超过普通涨停幅度。这里仅按档案记录的涨停价，剔除 5% 类上限。
    stop = (
        top.notna()
        & (x.close > 0)
        & (x.vol > 0)
        & (x.pre_close > 0)
        & (top > 1.07 * x.pre_close)
        & (top < 1.46 * x.pre_close)
    )
    ok = stop & (np.rint(x.close * 100) == np.rint(top * 100))
    locked = (np.rint(x.low * 100) == np.rint(top * 100)) & (
        np.rint(x.high * 100) == np.rint(top * 100)
    )
    assert (x.low[ok] <= x.close[ok] + 1e-8).all()
    return int(day), list(x.index[ok]), list(x.index[ok & locked])


def prices():
    """2015-12 至 2021-12 的全市场价格。连板按相邻交易日重置，忽略复牌特殊处理。"""
    q = master()["stocks"]
    path = verify(
        OLD / "calendar.csv",
        "7a7b2502121bb5b441e2fdbf80c4c786e26d09cbace408b16308b36a9b83d1c2",
    )
    dates = pd.read_csv(path, dtype=str).trade_date.to_numpy(str)
    listed = {k: dates.searchsorted(start) for k, (_, start, _) in q.items() if start}
    out = []
    last = {}
    with ThreadPoolExecutor(4) as pool:
        for i, (day, codes, sealed) in enumerate(pool.map(rows, dates)):
            chain = {c: last.get(c, 0) + 1 for c in codes}
            fixed = set(sealed)
            for c, h in chain.items():
                out.append(
                    (day, c, h, c in fixed, i - listed[c] if c in listed else -1)
                )
            last = chain
    return pd.DataFrame(
        out, columns=["day", "ts_code", "price_height", "locked", "price_age"]
    )


def consecutive(e, days):
    """仅用已发生的 U 记录。没有下一次开板或最终连板数参与。"""
    g = e.sort_values(["ts_code", "day"]).copy()
    g["pos"] = days.searchsorted(g.day)
    g["age"] = g.pos - days.searchsorted(g.listing)
    assert np.array_equal(g.age.lt(60), g.young)
    restart = g.ts_code.ne(g.ts_code.shift()) | g.pos.diff().ne(1)
    g["streak"] = g.groupby(restart.cumsum()).cumcount() + 1
    return g.sort_values(["day", "ts_code"]).reset_index(drop=True)


def top_by(g, ix, col="height", mask=None):
    if mask is not None:
        g = g[mask]
    return g.groupby("day")[col].max().reindex(ix, fill_value=0)


def high(v, w=5, level=12):
    return v.rolling(w, min_periods=w).sum().ge(w * level)


def data(raw=None):
    e, z = limits()
    z = z.copy()
    e = consecutive(e, z.index)
    # 日事件在 2019 年 11 月底才开始，2017 年前的历史天数仅在区分 60 日以内时使用。
    z["streak"] = top_by(e, z.index, "streak")
    z["mature_streak"] = top_by(e, z.index, "streak", ~e.young)
    z["ma5"] = z.board.rolling(5).mean()
    z["old5"] = z.older_top.rolling(5).mean()
    z["all_hi"] = high(z.board)
    z["old_hi"] = high(z.older_top)
    z["delta"] = z.all_hi & ~z.old_hi
    z["distinct"] = z.delta & (z.index >= MAIN)
    z["initial"] = top_by(e, z.index, "height", e.age.add(1).eq(e.height))
    z["opened"] = top_by(e, z.index, "height", e.age.add(1).ne(e.height))
    if raw is not None:
        z["price_count"] = raw.groupby("day").size().reindex(z.index)
        z["from_price"] = top_by(raw, z.index, "price_height")
        z["price_old"] = top_by(raw, z.index, "price_height", raw.price_age.ge(60))
        z["price_unlocked"] = top_by(raw, z.index, "price_height", ~raw.locked)
        z.loc[
            z.index > raw.day.max(), ["from_price", "price_old", "price_unlocked"]
        ] = np.nan
        e = e.merge(raw, how="left", validate="one_to_one", on=["day", "ts_code"])
    return e, z


def diagnosis(e, z):
    """对外保留计数、日期及证据，不把不存在的早期反事实补成 0。"""
    q = z.loc[MAIN:].copy()
    q["streak_hot"] = high(z.streak).loc[q.index]
    q["streak_old"] = high(z.mature_streak).loc[q.index]
    q["fails"] = q.board.ne(q.streak)
    q["hot_from_close"] = high(z.from_price).astype(float)
    q["old_from_close"] = high(z.price_old).astype(float)
    q.loc[q.index > 20211231, ["hot_from_close", "old_from_close"]] = np.nan
    assert q.streak_hot.eq(q.all_hi).all() and q.streak_old.eq(q.old_hi).all()
    m = q.loc[:20211231]
    assert m.hot_from_close.eq(m.all_hi).all() and m.old_from_close.eq(m.old_hi).all()
    days = e[e.day.ge(MAIN)]
    errors = days[days.height.ne(days.streak)]
    focus = days[days.young & days.height.ge(12)].copy()
    assert focus.height.eq(focus.age + 1).all() and focus.height.eq(focus.streak).all()
    items = master()["names"]
    focus["name"] = [name_at(items, c, t) for c, t in zip(focus.ts_code, focus.day)]
    return dict(
        market=q.reset_index(),
        ipo=focus,
        discrepancies=errors[
            ["day", "ts_code", "listing", "height", "streak", "age", "price_height"]
        ],
    )
