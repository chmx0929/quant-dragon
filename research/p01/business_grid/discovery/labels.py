"""次日开盘进场和最早可卖交易日。未来价格仅用于离线标签和成交，不进入特征。"""

from types import SimpleNamespace
import numpy as np
from ..settings import START, END, require, COST
from .common import init, table
from .links import DIR
from ..peers import load_panel
import pandas as pd


def quotes(p):
    begin = p.pos[START]
    stop = p.pos[END] + 1
    opening = p.open
    both = (
        p.bounded
        & ~p.halted
        & (opening > 0)
        & (opening >= p.floor - 1e-8)
        & (opening <= p.ceiling + 1e-8)
    )
    buy = both & p.valid & p.seasoned & (opening < p.ceiling - 1e-8) & (p.pre_close > 0)
    sell = both & (opening > p.floor + 1e-8)
    require(
        np.max(np.abs(opening[buy] * 100 - np.rint(opening[buy] * 100))) < 1e-6,
        "开盘价不是分报价",
    )
    gap = np.full_like(p.open, np.inf)
    gap[buy] = np.round((opening[buy] / p.pre_close[buy] - 1) * 10000, 8)
    ix = np.arange(stop, dtype=np.int32)[:, None]
    offers = np.minimum.accumulate(np.where(sell[:stop], ix, stop)[::-1], axis=0)[
        ::-1
    ].copy()
    # 统一使用 stop 表示出界。不会利用样本后的价格断定成交。
    offers = np.vstack([offers, np.full((1, len(p.codes)), stop, dtype=np.int32)])
    gap[stop:] = np.inf
    return SimpleNamespace(
        gap=gap, offers=offers, begin=begin, stop=stop, buy=buy, sell=sell
    )


def target(p, book, t, j, h=3, gap=300):
    entry = t + 1
    end = book.offers[np.minimum(entry + h, book.stop), j]
    actual = book.gap[entry, j] < gap
    # 未达到价格条件则没有头寸。用统一最短成熟期，停牌延迟到真正可卖为止。
    mature = np.where(actual, end, np.minimum(entry + h, book.stop))
    ok = mature < book.stop
    val = np.where(ok, 0.0, np.nan)
    hit = ok & actual
    val[hit] = (
        p.aopen[end[hit], j[hit]] / p.aopen[entry[hit], j[hit]] * (1 - COST) - 1
    ) * 100
    require(
        (end[hit] >= entry[hit] + h).all() and np.isfinite(val[hit]).all(),
        "标签违反 T+1 或价格缺失",
    )
    return val, mature, actual


def main():
    init()
    p, _ = load_panel()
    book = quotes(p)
    days = pd.read_csv(DIR / "market.csv", dtype={"day": str})
    records = []
    for r in days.itertuples():
        t = r.t
        rows = np.flatnonzero(p.available[t] & p.bounded[t] & np.isfinite(p.ret[t]))
        d = dict(day=r.day, t=t, n=len(rows))
        for h in (1, 3, 7):
            y, until, filled = target(p, book, np.full(len(rows), t), rows, h)
            d[f"n{h}"] = int(np.isfinite(y).sum())
            d[f"late{h}"] = int((until > t + h + 1).sum())
        records.append(d)
    table(DIR / "maturity.csv", pd.DataFrame(records))


if __name__ == "__main__":
    main()
