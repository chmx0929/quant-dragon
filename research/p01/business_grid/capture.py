"""先验收原引擎。宽表从全主板逐日提取，板块、概念、角色都不作前置过滤。"""

import pickle
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from datahub.minute_io import tail30_return
from engine.v7_peer import Book
from engine.v7_universe import stock_name
from online.p01.roles_market import Market
from online.p01.roles_pick import above, setup
from research.p01 import verify_online as ref
from scripts.rebuild_tail30_cache import MIN_DIR

from .settings import CROSS, END, MA, OUT, START, check, csv, require, save


def tail_batch(item):
    code, days = item
    path = MIN_DIR / (code.replace(".", "_") + ".parquet")
    if not path.exists():
        return {}
    frame = pd.read_parquet(path, columns=["trade_time", "close"], use_threads=False)
    times = pd.to_datetime(frame.trade_time)
    dt = times.dt.normalize()
    wanted = pd.to_datetime(list(days))
    keep = dt.isin(wanted)
    return {
        (date.strftime("%Y%m%d"), code): tail30_return(g, date.strftime("%Y%m%d"))
        for date, g in frame[keep].groupby(dt[keep])
    }


def width(p, market):
    picks, contexts, sec_prices, sec_ids = [], [], [], {}
    mv = np.full_like(p.all_pct, np.nan, dtype=np.float32)
    for t in range(p.pos[START], p.pos[END] + 1):
        day = p.days[t]
        f = market.features(day)
        ctx = f["sector"]
        cap = f["mv"]
        mv[t] = [cap.get(c) for c in p.all_codes]
        contexts.append(
            dict(
                t=t,
                day=day,
                score=f["score"],
                count=f["count"],
                bull=f["bull"],
                stamp=f["stamp"],
                groups=len(f["bullish"]),
            )
        )
        if f["score"] < 30 or f["count"] < 40:
            continue
        ok = (
            p.available[t]
            & (p.pct[t] > 3)
            & (p.pct[t] <= 10.5)
            & (p.amount[t] >= 80000)
        )
        sectors = {}
        for j in np.flatnonzero(ok):
            c = p.codes[j]
            value = cap.get(c)
            if not value or not 0 < value <= 1200:
                continue
            z = p.adj[t - 60 : t, j]
            a, r = p.amount[t - 20 : t, j], p.pct[t - 20 : t, j]
            amt, px = p.amount[t, j], p.adj[t, j]
            if not (
                np.isfinite(z).all()
                and above(px, z[-28:].mean())
                and amt > a[-5:].mean()
                and a[r > 0].sum() >= a[r < 0].sum()
            ):
                continue
            align = sum(
                1 << k
                for k, (x, y, w) in enumerate(MA)
                if above(z[-x:].mean(), z[-y:].mean())
                and above(z[-y:].mean(), z[-w:].mean())
            )
            cross = sum(
                1 << k
                for k, x in enumerate(CROSS)
                if above(px, z[-x:].mean()) and not above(z[-1], z[-x - 1 : -1].mean())
            )
            if not align or not cross:
                continue
            # 行业只做旁路标记，任何失败都保留该股票进入业务概念检验。
            name = ctx["industries"].get(c)
            if name not in sectors:
                sectors[name] = market.sectors.signal(ctx, name, f["bull"])
            s = sectors[name]
            gain = strength = np.nan
            sid = -1
            if s:
                key = (name, s["sector_etf_code"])
                if key not in sec_ids:
                    sec_ids[key] = len(sec_ids)
                    q = (
                        market.sectors.fine[name]
                        if key[1] is None
                        else market.sectors.funds[key[1]][1]
                    )
                    sec_prices.append(q[0])
                sid = sec_ids[key]
                ref_px = p.adj[s["low"], j]
                if np.isfinite(ref_px) and ref_px > 0:
                    gain = float(px / ref_px - 1)
                strength = s["strength"]
            rising = len(set(f["members"].get(c, [])) & f["bullish"])
            online = bool(gain >= 0 and (not f["bull"] or rising))
            picks.append(
                dict(
                    t=t,
                    j=j,
                    day=day,
                    code=c,
                    name=stock_name(p.master, c, day),
                    score=f["score"],
                    count=f["count"],
                    bull=f["bull"],
                    mv=value,
                    pct=p.pct[t, j],
                    amount=amt / 1e5,
                    volume=amt / a[-5:].mean(),
                    align=align,
                    cross=cross,
                    setup=setup(z, px, a, r, amt),
                    online=online,
                    sector=name,
                    sid=sid,
                    ogain=gain,
                    ostrength=strength,
                    orising=rising,
                )
            )
    df = pd.DataFrame(picks)
    print("wide", len(df), "stocks", df.code.nunique(), flush=True)
    np.save(OUT / "daily_cap.npy", mv)
    np.save(OUT / "industry_close.npy", np.array(sec_prices))
    csv("market_days.csv", pd.DataFrame(contexts))
    df.to_parquet(OUT / "before_tail.parquet", index=False)
    return df


def tails(df):
    requests = defaultdict(set)
    for r in df.itertuples():
        requests[r.code].add(r.day)
    vals = {}
    with ThreadPoolExecutor(max_workers=6) as workers:
        for k, part in enumerate(workers.map(tail_batch, requests.items()), 1):
            vals.update(part)
            if k % 500 == 0:
                print("tail30", k, "/", len(requests), flush=True)
    df["tail"] = [vals.get((r.day, r.code)) for r in df.itertuples()]
    print("missing", df["tail"].isna().sum(), flush=True)
    csv("missing_tail.csv", df[df["tail"].isna()])
    df.to_parquet(OUT / "universe.parquet", index=False)


def main():
    check()
    print("checking price snapshot", flush=True)
    p = ref.panel()
    with np.load(ref.PRICE, allow_pickle=False) as source:
        p.high = source["high"]
    p.aopen = p.open * p.factor
    print("book", flush=True)
    book = Book(p)
    with (OUT / "panel.pkl").open("wb") as stream:
        pickle.dump((p, book.waves), stream, protocol=5)
    print("market", flush=True)
    m = Market(p, replay=True)
    print("baseline", flush=True)
    actual = ref.simulate(m, book)
    for key, values in actual.items():
        csv("reference_" + key + ".csv", pd.DataFrame(values))
    result = ref.compare(p, book, actual)
    require(
        result["days"] == 1192 and result["closed"] == 96 and result["wins"] == 54,
        "基线不符",
    )
    save("reference.json", result)
    print("verified", result["net_pct"], result["dd_pct"], flush=True)
    df = width(p, m)
    tails(df)


if __name__ == "__main__":
    main()
