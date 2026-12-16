"""独立早期样本。沿用生产证券主档、交易界限和同群发现顺序，禁止回填当时未上市的概念。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
import pickle
import json

import numpy as np
import pandas as pd
from engine import v7_universe, v7_peer
from engine.v7_limits import halted_at
from online.p01 import roles_data as rd, roles_market
from ..settings import require
from . import vintage, pool
from .common import ROOT, table, dump, digest, init

DIR = vintage.DIR
SRC = vintage.SRC
FIRST = "20170103"
LAST = "20211231"
STORE = DIR / "features"
FIELDS = [
    "open",
    "high",
    "low",
    "close",
    "pre_close",
    "pct_chg",
    "amount",
    "adj_factor",
    "up_limit",
    "down_limit",
    "total_mv",
]


def calendar():
    frame = pd.read_csv(DIR / "calendar.csv", dtype={"trade_date": str})
    require(
        len(frame) == 1484
        and frame.trade_date.is_monotonic_increasing
        and frame.trade_date.is_unique,
        "早期日期断档",
    )
    return frame


def read_parts(name):
    files = sorted((SRC / name).glob("*.parquet"))
    return pd.concat(
        [pd.read_parquet(f, use_threads=False) for f in files], ignore_index=True
    )


def reference():
    frame = calendar()
    days = frame.trade_date.to_list()
    index = frame.close.to_numpy(float)
    master = rd.read(v7_universe.CACHE)
    codes, valid, seasoned, delisted = rd.population(master, days)
    col = {code: j for j, code in enumerate(codes)}
    pos = {day: i for i, day in enumerate(days)}
    require(len(days) - pos[FIRST] == 1217 and days[-1] == LAST, "交易所日历错误")
    st = read_parts("stock_st")
    require(set(days) == set(st.trade_date), "历史ST不完整")
    st = st[st.ts_code.isin(col)]
    flagged = np.zeros_like(valid)
    flagged[st.trade_date.map(pos), st.ts_code.map(col)] = True
    stops = pd.read_parquet(DIR / "halts.parquet")
    require(
        digest(DIR / "halts.parquet")
        == json.loads((DIR / "halts.json").read_bytes())["sha256"],
        "停牌记录变化",
    )
    q = stops.loc[stops.ts_code.isin(col) & stops.trade_date.isin(pos)].copy()
    ok = q.suspend_timing.fillna("").apply(lambda text: halted_at([text], "09:30"))
    q = q[ok]
    halted = np.zeros_like(valid)
    halted[q.trade_date.map(pos), q.ts_code.map(col)] = True
    pre = int((flagged & valid).sum())
    valid &= ~flagged
    p = SimpleNamespace(
        days=days,
        pos=pos,
        codes=codes,
        col=col,
        index=index,
        valid=valid,
        seasoned=seasoned,
        delisted=delisted,
        halted=halted,
        all_col=col,
    )
    info = dict(
        start=days[0],
        stop=days[-1],
        sessions=len(days),
        n=len(days) - pos[FIRST],
        stocks=len(codes),
        st=int(flagged.sum()),
        new_st=pre,
        halts=int(halted.sum()),
    )
    print(info, flush=True)
    return p, info


def quotes(day, col):
    def part(name):
        a = pd.read_parquet(SRC / name / (day + ".parquet"), use_threads=False)
        require(
            a.trade_date.eq(day).all() and a.ts_code.is_unique,
            "重复代码或拼接错误 " + day,
        )
        return a.set_index("ts_code")

    x = part("daily")
    y = part("adj_factor")
    z = part("stk_limit")
    m = part("daily_basic")
    base = x.index.intersection(col)
    units = np.asarray([col[c] for c in base], int)
    price = np.column_stack(
        [
            x.loc[base, FIELDS[:7]].to_numpy(float),
            y.adj_factor.reindex(base).to_numpy(float),
            z[["up_limit", "down_limit"]].reindex(base).to_numpy(float),
            m.total_mv.reindex(base).to_numpy(float),
        ]
    )
    return day, units, price, len(x)


def assemble(p, days):
    vals = [np.full_like(p.valid, np.nan, dtype=float) for k in FIELDS]
    start = perf_counter()
    totals = []
    with ThreadPoolExecutor(4) as executor:
        for i, (day, u, rows, n) in enumerate(
            executor.map(lambda d: quotes(d, p.col), days)
        ):
            t = p.pos[day]
            require(p.days[t] == day, "乱序")
            for dest, arr in zip(vals, rows.T, strict=True):
                dest[t, u] = arr
            totals.append(
                dict(
                    day=day,
                    raw=n,
                    main=len(u),
                    factor=int(np.sum(~(rows[:, 7] > 0))),
                    limits=int(np.sum(~rd.regular(rows[:, 8], rows[:, 9]))),
                    mv=int(np.sum(~(rows[:, 10] > 0))),
                )
            )
            if (i + 1) % 150 == 0:
                print(
                    day, i + 1, len(days), round(perf_counter() - start, 1), flush=True
                )
    (
        p.open,
        p.high,
        p.low,
        p.close,
        p.pre_close,
        p.pct,
        p.amount,
        p.factor,
        p.ceiling,
        p.floor,
        mv,
    ) = vals
    p.bounded = rd.regular(p.ceiling, p.floor)
    traded = np.isfinite(p.close)
    invalid = traded & ~(
        (p.high >= p.close)
        & (p.close >= p.low)
        & (p.open >= p.low)
        & (p.open <= p.high)
        & (p.low > 0)
        & (p.amount > 0)
        & (p.factor > 0)
        & (p.pre_close > 0)
        & np.isfinite(p.pct)
    )
    t, j = np.where(invalid)
    df = pd.DataFrame(
        dict(
            day=np.asarray(p.days)[t],
            code=np.asarray(p.codes)[j],
            price=p.close[t, j],
            factor=p.factor[t, j],
            pre_close=p.pre_close[t, j],
            amount=p.amount[t, j],
        )
    )
    print("invalid", len(t), df.head(4).to_dict("records"), flush=True)
    if len(t) > 0:
        table(DIR / "invalid.csv", df)
    require(not invalid.any(), "原价与成交、OHLC 或因子不匹配")
    rd.reprice(p)
    p.aopen = p.open * p.factor
    return pd.DataFrame(totals), mv / 1e4


def concepts(p):
    ref = pd.read_csv(ROOT / "features/dates.csv", dtype=str)
    require(
        len(ref) == 323
        and ref.code.is_unique
        and ref.k.tolist() == list(map(str, range(323))),
        "概念索引错误",
    )
    data = np.full((len(p.days), 323), np.nan)
    counts = []
    for i, r in enumerate(ref.itertuples()):
        if r.listed <= LAST:
            d = pd.read_parquet(SRC / "ths_daily" / (r.code + ".parquet"))
            require(
                d.trade_date.is_unique
                and d.trade_date.ge(r.listed).all()
                and d.ts_code.eq(r.code).all(),
                "指数上市前数据",
            )
            d = d[d.trade_date.isin(p.pos)]
            data[d.trade_date.map(p.pos).to_numpy(int), i] = d.close.to_numpy(float)
        seen = np.flatnonzero(np.isfinite(data[:, i]))
        counts.append(
            dict(
                k=i,
                name=r.name,
                code=r.code,
                listed=r.listed,
                first=p.days[seen[0]] if len(seen) else "",
                last=p.days[seen[-1]] if len(seen) else "",
                n=len(seen),
            )
        )
    return data, pd.DataFrame(counts)


def restrictions(p):
    stock = read_parts("share_float")
    notice = pd.concat(
        [read_parts("anns_d"), pd.read_parquet(ROOT / "inputs/notice.parquet")],
        ignore_index=True,
    )
    notice = notice[
        notice.ts_code.isin(p.col) & notice.ann_date.le(LAST)
    ].drop_duplicates()
    notice["eligible"] = [
        pool.visible(ann, tm)
        for ann, tm in zip(notice.ann_date, notice.rec_time, strict=True)
    ]
    with patch.object(pool, "START", FIRST), patch.object(pool, "END", LAST):
        _, unlock, _ = pool.unlocks(p, stock, True, False)
        inquiry, log = pool.cases(p, notice, True)
    table(DIR / "investigations.csv", log)
    table(DIR / "releases.parquet", stock)
    return inquiry, unlock


def build(smoke):
    init()
    STORE.mkdir(exist_ok=True, parents=True)
    p, info = reference()
    data, coverage = concepts(p)
    table(DIR / "themes.csv", coverage)
    print(
        "themes", int(coverage.n.gt(0).sum()), int((coverage.n > 60).sum()), flush=True
    )
    days = p.days[:smoke] if smoke else p.days
    if not smoke:
        raw = json.loads((DIR / "raw.json").read_bytes())
        require(
            not raw["errors"] and raw["done"] == raw["tasks"] == 7863,
            "行情回补尚未就绪",
        )
    daily, mv = assemble(p, days)
    print("quotes", daily.drop(columns="day").sum().to_dict(), flush=True)
    if smoke:
        return
    table(DIR / "quotes.csv", daily)
    inquiry, unlock = restrictions(p)
    start = p.pos[FIRST]
    use = p.available & p.bounded & np.isfinite(p.ret)
    forbidden = inquiry | unlock
    annual = pd.DataFrame(
        dict(
            day=p.days,
            price=np.isfinite(p.close).sum(axis=1),
            main=use.sum(axis=1),
            case=(use & inquiry).sum(axis=1),
            unlock=(use & unlock).sum(axis=1),
            eligible=(use & ~forbidden).sum(axis=1),
            theme=np.isfinite(data).sum(axis=1),
            halt=(p.halted & np.isfinite(p.open)).sum(axis=1),
        )
    )
    table(DIR / "daily.csv", annual)
    require(annual.eligible[start:].min() > 1200, "某日股票池异常")
    m = pd.DataFrame(
        dict(
            t=range(start, len(p.days)),
            day=p.days[start:],
            score=0,
            count=0,
            bull=[roles_market.bull(p.index, t) for t in range(start, len(p.days))],
        )
    )
    table(STORE / "market_days.csv", m)
    np.savez_compressed(STORE / "bounds.npz", low=p.low, codes=p.codes, days=p.days)
    np.save(STORE / "daily_cap.npy", mv.astype("float32"))
    np.save(STORE / "concept_close.npy", data)
    np.savez_compressed(
        STORE / "exclusions.npz", all=forbidden, unlock=unlock, inquiry=inquiry
    )
    print("detect", len(p.days), flush=True)
    waves = v7_peer.detect(p)
    require(len(waves) < 32768, "行情群下标过大")
    info.update(
        waves=len(waves),
        themes=int(coverage.n.gt(0).sum()),
        eligible=int(annual.eligible[start:].sum()),
        risk=int((use & forbidden)[start:].sum()),
    )
    with (STORE / "panel.pkl").open("wb") as fp:
        pickle.dump((p, waves), fp, protocol=5)
    info["sha256"] = digest(STORE / "panel.pkl")
    dump(STORE / "meta.json", info)
    print(info, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--smoke", type=int, default=0)
    build(cli.parse_args().smoke)
