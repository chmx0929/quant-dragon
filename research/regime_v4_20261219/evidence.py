"""从封存的涨停个股、上市日期与分钟行情核对 L50H 的关键假设。

这些文件只在信号、买卖和估价结束后读取。分钟条数与上市年限只解释交易，不能反推申报。
"""

from __future__ import annotations
import io
import numpy as np
import pandas as pd
from .panel import ROOT, OUT, IDENT, verify
from .rawcheck import OLD, MASTER, Plain
from .validation import persist


def read_table(name):
    return pd.read_csv(OUT / f"{name}.csv")


def minute_rows():
    minute = verify(
        ROOT / "tests/release/sample/minute.npz",
        "f5a4e23c2b8c0f5439ca47c6c7ccef0ec96df5db64103a02c178b252f8fd3ae6",
    )
    orders = read_table("orders").query("lowered")
    changes = read_table("trades_changed").set_index("buy")
    omitted = (
        read_table("omitted")
        .query("source=='L50H' and mode=='matched' and period=='direct'")
        .set_index("day")
    )
    with np.load(minute, allow_pickle=False) as z:
        for row in orders.itertuples():
            key = f"{row.symbol}_{row.day}"
            item = dict(
                signal=row.signal,
                day=row.day,
                symbol=row.symbol,
                reference=row.ref,
                open=row.open,
                low=row.low,
                bid_v4=row.v4_bid,
                bid=row.bid,
                paid=row.paid,
                filled=row.filled,
                clearance=row.clearance,
                improved=row.paid > 0 and row.paid < row.v4_paid,
                open_below=row.open < row.bid,
                evidence="缺分钟",
                logedge=changes.logedge.get(row.day),
                missed_direct_diff=omitted.alone_gain.get(row.day),
            )
            if key in z:
                q = z[key]
                assert q.ndim == 2 and q.shape[1] == 5 and (np.diff(q[:, 0]) > 0).all()
                assert q[:, 3].min() == row.low and q[:, 2].max() <= row.high
                hit = q[:, 3] < row.bid
                assert bool(hit.any()) == row.filled
                item.update(
                    evidence="有分钟",
                    observed_min=len(q),
                    first_clear=int(q[hit, 0][0]) if hit.any() else None,
                    last_clear=int(q[hit, 0][-1]) if hit.any() else None,
                    minutes_under=hit.sum(),
                    minutes_under_v4=int((q[:, 3] < row.v4_bid).sum())
                    if row.v4_order
                    else None,
                )
            else:
                assert not row.filled
            yield item


def limits():
    # 跟踪到 2026-12-04。后续追加的缓存不能进入本研究。
    old = verify(
        OLD / "breadth/events.parquet",
        "c450cb65ea3021782ad4b2e9fd76afefcefc3a26339813667e0ff9ce3a635fdb",
    )
    earlier = pd.read_parquet(old).query("limit=='U'")
    market = Plain(io.BytesIO((ROOT / "data/limit/limit_list.pkl").read_bytes())).load()
    rows = [
        (key, row["ts_code"], row.get("limit_times"))
        for key, items in market.items()
        if "20220101" <= key <= "20261204"
        for row in items
        if row["limit"] == "U"
    ]
    columns = ["trade_date", "ts_code", "limit_times"]
    entries = pd.concat(
        [earlier[columns], pd.DataFrame(rows, columns=columns)], ignore_index=True
    )
    entries["day"] = entries.trade_date.astype(int)
    heights = entries.limit_times.fillna(1).astype(int)
    entries["height"] = heights
    # 少量原件的连板字段为 0。线上只替换缺失值，保留原数参与当日最大值。
    assert heights.ge(0).all() and not entries.duplicated(["day", "ts_code"]).any()
    info = verify(
        MASTER, "84be74a11f37e81541a52c8162451b5ce7c827750041f8c14cabf76e83807827"
    )
    stocks = Plain(io.BytesIO(info.read_bytes())).load()["stocks"]
    # 名录只用于已知上市日的归因。遇曾经更名的代码，使用已核实的同一上市日。
    stocks["300114.SZ"] = stocks["302132.SZ"]
    original = pd.read_csv(IDENT / "market.csv").set_index("day")
    days = original.index.to_numpy()
    listing = np.array([int(stocks[code][1]) for code in entries.ts_code])
    age = days.searchsorted(entries.day) - days.searchsorted(listing)
    assert (age >= 0).all()
    entries["young"] = age < 60
    entries["listing"] = listing
    seen = entries.groupby("day")
    mature = entries[~entries.young].groupby("day")
    summary = original[["count", "board"]].copy()
    summary["hits"] = seen.ts_code.nunique()
    summary["height"] = seen.height.max()
    summary["older_hits"] = mature.ts_code.nunique().reindex(
        seen.size().index, fill_value=0
    )
    summary["older_top"] = mature.height.max().reindex(seen.size().index, fill_value=0)
    recent = summary.loc[20200101:]
    assert (recent["count"] == recent.hits).all() and (
        recent.board == recent.height
    ).all()
    return entries, summary


def leaders(entries, table):
    orders = read_table("orders").query("half")
    for r in orders.itertuples():
        group = table.loc[: r.signal].tail(5)
        assert group.height.mean() == r.heat5
        for day, row in group.iterrows():
            top = entries[
                (entries.day == day) & (entries.height == row.height)
            ].sort_values("ts_code")
            yield dict(
                signal=r.signal,
                day=day,
                symbol=r.symbol,
                filled=r.filled,
                heat5=r.heat5,
                older_heat5=group.older_top.mean(),
                height=row.height,
                older_top=row.older_top,
                all_young=top.young.all(),
                leaders="|".join(top.ts_code),
                listed="|".join(top.listing.astype(str)),
            )


def main():
    m = persist("minute_bids", minute_rows())
    print(
        "调价及分钟覆盖", len(m), m.observed_min.notna().sum(), "改善", m.improved.sum()
    )
    print(
        m.loc[
            m.improved & m.minutes_under.le(1),
            [
                "day",
                "symbol",
                "clearance",
                "minutes_under",
                "first_clear",
                "missed_direct_diff",
            ],
        ]
    )
    z, s = limits()
    orders = read_table("orders")
    # 仅替换能取得独立逐只明细的部分，缺失日期在这里仍用原时间序列。
    count = s.hits.fillna(s["count"])
    cold = 3 * count.rolling(20).sum() / count.shift().rolling(60).sum()
    heat = s.height.fillna(s.board).rolling(5).mean()
    exact = s.hits.notna().rolling(61).sum().eq(61)
    w = orders[["signal", "symbol", "lowered", "half", "ratio", "heat5"]].set_index(
        "signal"
    )
    w["complete"] = exact.reindex(w.index)
    w["recalc"] = cold.reindex(w.index)
    w["board"] = heat.reindex(w.index)
    assert (w.lowered == w.recalc.lt(0.95)).all() and (w.half == w.board.ge(12)).all()
    persist("limit_orders", w.reset_index())
    a = s.dropna(subset=["hits"])
    print(
        "涨停明细",
        len(a),
        "2020起",
        len(a.loc[20200101:]),
        "家数差异",
        a["count"].ne(a.hits).sum(),
        "最高板差异",
        a.board.ne(a.height).sum(),
        "下单窗口完整",
        w.complete.sum(),
    )
    persist("daily_limits", a.reset_index())
    h = persist("leaders", leaders(z, s))
    print(
        h.groupby("signal").agg(
            {
                "all_young": "sum",
                "heat5": "mean",
                "older_heat5": "mean",
                "filled": "all",
            }
        )
    )


if __name__ == "__main__":
    main()
