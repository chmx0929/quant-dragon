"""Historical negative controls from original 2010–2016 quotes, separate from the development tape.

No portfolio is computed here. Market sentiment before the official list begins is a proxy.
The data cannot recover the time of every historical announcement or manual review.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from time import perf_counter

import numpy as np
import pandas as pd
from numba import set_num_threads
from threadpoolctl import threadpool_limits

from engine.a21337_peer import graph, local_groups, peer_features
from online.a21337 import risk
from research.p01.business_grid.discovery import vintage
from . import distant_risk as risks, distant_source as raw
from .data import put, read, digest, cents

HOME = risks.HOME
START = "20110101"
COLUMNS = "open high low close pre_close amount pct_chg adj_factor total_mv reference up_limit down_limit auction".split()


def path(key, day):
    root = (
        vintage.SRC
        if day >= raw.OLD and key in ("daily", "adj_factor", "daily_basic")
        else raw.FOLDER
    )
    return root / key / (day + ".parquet")


def universe(days):
    main = risks.verified(raw.FOLDER / "master.parquet").set_index("ts_code")

    def read_codes(d):
        key = path("daily", d)
        return pd.read_parquet(
            key, columns=["ts_code"], use_threads=False
        ).ts_code.tolist()

    initial = {}
    with ThreadPoolExecutor(4) as pool:
        for day, syms in zip(days, pool.map(read_codes, days)):
            for k in syms:
                if risk.MAIN.fullmatch(k):
                    initial.setdefault(k, day)
    codes = np.array(sorted(initial))
    known = main.reindex(codes).fillna("")
    # Historical codes later retired via a code change can be absent from the current master.
    # Such codes are seen only from their first print, with an extra 60-session waiting period.
    listing = known.list_date.to_numpy()
    start = np.asarray([initial[v] for v in codes])
    dates = np.where((listing == "") | (start < listing), start, listing)
    master = pd.DataFrame(
        dict(
            list_date=dates,
            delist_date=known.delist_date.to_numpy(),
            first_seen=start,
            known=listing != "",
        ),
        index=codes,
    )
    master.to_csv(HOME / "universe.csv", index_label="code")
    return master


def per_day(task):
    d, excluded, codes = task

    def read_day(k):
        frame = risks.verified(path(k, d))
        assert (
            len(frame) > 0 and frame.ts_code.is_unique and frame.trade_date.eq(d).all()
        )
        return frame.set_index("ts_code")

    prices = read_day("daily")
    adj = read_day("adj_factor")
    mv = read_day("daily_basic")
    bounds = read_day("stk_limit")
    auction = read_day("stk_auction_o")
    merged = prices[
        ["open", "high", "low", "close", "pre_close", "amount", "pct_chg"]
    ].join(
        bounds[["pre_close", "up_limit", "down_limit"]].rename(
            columns={"pre_close": "reference"}
        )
    )
    board = (~merged.index.isin(excluded)) & merged.up_limit.gt(0)
    locked = merged.index[board & merged.close.eq(merged.up_limit)].tolist()
    broken = merged.index[
        board & merged.high.eq(merged.up_limit) & merged.close.lt(merged.up_limit)
    ].tolist()
    m = merged.reindex(codes)
    m["adj_factor"] = adj.adj_factor
    m["total_mv"] = mv.total_mv
    reliable = auction.amount.gt(0) & auction.vol.gt(0)
    m["auction"] = auction.open.where(reliable, 0.0)
    return (
        m[COLUMNS].to_numpy(float),
        locked,
        broken,
        int(prices.pct_chg.gt(0).sum()),
        int(prices.pct_chg.lt(0).sum()),
    )


def proxy_score(positive, negative, count, broken, highest):
    def scale(x, lo, hi):
        return min(100, max(0, (x - lo) / (hi - lo) * 100))

    parts = [
        (scale(positive / (positive + negative), 0.3, 0.7), 0.4),
        (scale(count, 10, 110), 0.25),
    ]
    if count + broken:
        parts.append((scale(count / (count + broken), 0.35, 0.9), 0.2))
    if highest:
        parts.append((scale(highest, 1, 8), 0.15))
    return round(sum(v * w for v, w in parts) / sum(w for _, w in parts))


def load(days, master, st):
    start = perf_counter()
    data = np.full((len(days), len(master), len(COLUMNS)), np.nan)
    market = []
    streak = {}
    tasks = ((d, st[d], master.index) for d in days)
    with ThreadPoolExecutor(4) as pool:
        for t, (values, upper, failed, pos, neg) in enumerate(pool.map(per_day, tasks)):
            data[t] = values
            streak = {sym: streak.get(sym, 0) + 1 for sym in upper}
            highest = max(streak.values(), default=0)
            score = proxy_score(pos, neg, len(upper), len(failed), highest)
            market.append(
                dict(
                    day=days[t],
                    score=score,
                    count=len(upper),
                    broken=len(failed),
                    board=highest,
                    up=pos,
                    down=neg,
                )
            )
            if t % 160 == 0:
                print(
                    "historical data",
                    days[t],
                    round(perf_counter() - start, 1),
                    flush=True,
                )
    return SimpleNamespace(
        **{k: data[:, :, j] for j, k in enumerate(COLUMNS)}
    ), pd.DataFrame(market)


def arrays(days, master, q, market, special, halted, blocked, *, anchors=None):
    n = len(days)
    codes = np.asarray(master.index, dtype="U9")
    listing = days.searchsorted(master.list_date.to_numpy())
    end = master.delist_date.to_numpy()
    ended = (end != "") & (days[:, None] >= end)
    seasoned = np.arange(n)[:, None] >= listing + 60
    suitable = seasoned & ~special & ~ended
    have = np.isfinite(q.close)
    priced = (
        have
        & np.isfinite(
            q.open + q.high + q.low + q.pre_close + q.amount + q.pct_chg + q.adj_factor
        )
        & (q.adj_factor > 0)
        & (q.low > 0)
        & (q.amount > 0)
        & (q.pre_close > 0)
        & (q.high >= np.maximum(q.close, q.open))
        & (q.low <= np.minimum(q.close, q.open))
    )
    available = suitable & priced
    bounded = (
        np.isfinite(q.up_limit + q.down_limit)
        & (q.down_limit > 0)
        & (q.up_limit > q.down_limit)
        & (q.up_limit < 99999.0)
    )
    verified = (
        bounded
        & (abs(q.pre_close - q.reference) < 0.0051)
        & (q.reference > q.down_limit)
        & (q.reference < q.up_limit)
    )
    tradable = (
        priced
        & verified
        & ~halted
        & ~ended
        & (q.open >= q.down_limit)
        & (q.open <= q.up_limit)
    )
    auction = priced & (q.auction > 0) & (abs(q.auction - q.open) < 0.0051)
    adj = q.close * q.adj_factor
    series = np.where(priced, adj, np.nan)
    if anchors:
        # A quotation earlier than the first file is usable only for a later
        # return and as a mark. Never turn the missing prices into live bars.
        for code, row in anchors.items():
            j = master.index.get_loc(code)
            assert row["last_trade"] < days[0] and not priced[0, j]
            series[0, j] = row["close"] * row["adj_factor"]
    mark = pd.DataFrame(series).ffill().to_numpy()
    prior = np.zeros_like(available)
    r = np.full_like(mark, np.nan)
    r[1:] = mark[1:] / mark[:-1] - 1
    r[ended] = -1
    prior[1:] = suitable[:-1] & np.isfinite(mark[:-1]) & np.isfinite(r[1:])
    avg = np.where(prior, r, 0.0).sum(axis=1) / np.maximum(1, prior.sum(axis=1))
    excess = np.where(available, 100 * (r - avg[:, None]), np.nan)
    usable = available & bounded & np.isfinite(r)
    valid = usable & ~halted
    eligible = valid & ~blocked[0]
    pre = tradable & suitable & ~blocked[1]
    # All orders must have had an official price reference. Orders with sealed daily floors persist.
    sale = tradable & (q.open > q.down_limit)
    mark[ended] = 0.0
    opening = q.open * q.adj_factor
    # Delisted names with no trade or conversion data are reported separately as an economic loss.
    # The write-down does not create a sale in the log.
    coverage = []
    for year in sorted(set(d[:4] for d in days)):
        m = np.char.startswith(days, year)
        check = valid[m]
        coverage.append(
            dict(
                year=year,
                days=int(m.sum()),
                stocks=len(codes),
                raw=int(have[m].sum()),
                invalid=int((have[m] & ~priced[m]).sum()),
                valid=int(check.sum()),
                mean_universe=float(check.sum(axis=1).mean()),
                eligible=int(eligible[m].sum()),
                halted=int(halted[m].sum()),
                st=int(special[m].sum()),
                delisted=int(ended[m][-1].sum()),
                absent=int((~have[m] & suitable[m] & ~halted[m]).sum()),
                unconfirmed=int((check & ~auction[m]).sum()),
                unverified=int((check & ~verified[m]).sum()),
            )
        )
    put(HOME / "coverage.json", coverage)
    print("scope", coverage[-1], flush=True)
    obj = SimpleNamespace(
        n=n,
        days=days,
        codes=codes,
        market=market,
        eligible=eligible,
        allowed=pre,
        valid=valid,
        sale=sale,
        mark=mark,
        opening=opening,
        factor=q.adj_factor,
        cap=(q.total_mv / 10000).astype(np.float32),
        executable=tradable & suitable,
        auction=auction,
        auction_start=days[0],
        references=verified,
        open=cents(q.open),
        high=cents(q.high),
        low=cents(q.low),
        ref=cents(q.pre_close),
        ceil=cents(q.up_limit),
        floor=cents(q.down_limit),
        ended=ended,
        halted=halted,
        special=special,
    )
    return obj, excess, usable, adj


def features(a, q, excess, usable, adj, start_date=START):
    start = perf_counter()
    x = np.full((a.n, len(a.codes), 36), np.nan, np.float32)
    total = np.where(usable, q.amount, 0.0).sum(axis=1)
    index = int(a.days.searchsorted(start_date))
    result = np.full((a.n, 3), np.nan)

    def pct(a, b):
        return 100 * (a / b - 1)

    with np.errstate(invalid="ignore", divide="ignore"):
        x[:, :, 0] = q.pct_chg
        for pos, w in enumerate((3, 5, 10, 20), 1):
            x[w:, :, pos] = pct(adj[w:], adj[:-w])
        x[:, :, 5] = pct(q.close, q.open)
        x[:, :, 6] = np.where(
            q.high - q.low > 1.0e-10, (q.close - q.low) / (q.high - q.low), 0.5
        )
        x[:, :, 7] = q.amount / 100000
        x[:, :, 8] = q.close
        x[5:, :, 19] = pct(adj[4:-1], adj[:-5])
        for t in range(20, a.n):
            x[t, :, 9] = q.amount[t] / q.amount[t - 5 : t].mean(axis=0)
            for w, pos in ((5, 12), (20, 14)):
                ma = pct(adj[t], adj[t - w : t].mean(axis=0))
                x[t, :, pos] = np.where(abs(ma) <= 1.0e-10, 0.0, ma)
            x[t, :, 15] = pct(
                adj[t], (q.high[t - 10 : t] * q.adj_factor[t - 10 : t]).max(axis=0)
            )
            good = usable[t]
            if not good.any():
                continue
            result[t] = [
                np.mean(x[t, good, 14] > 0),
                np.mean(q.pct_chg[t, good] > 0),
                total[t] / total[t - 10 : t].mean(),
            ]
    x[~np.isfinite(x)] = np.nan
    a.market[["above20", "advance", "market_vol"]] = result
    with threadpool_limits(limits=4, user_api="blas"):
        for t in range(index, a.n):
            # T is absent from the graph, but the group observations for T are available at the close.
            peers, rho = graph(excess[t - 40 : t])
            groups, info = local_groups(peers[None], rho[None])
            assert not np.any(groups[0] == np.arange(len(a.codes))[:, None])
            x[t, :, 24:28] = info[0]
            x[t, :, 26] = np.nan
            peer_features(x[t : t + 1], groups, a.valid[t : t + 1])
            if (t - index) % 150 == 0:
                print(
                    "historical groups",
                    a.days[t],
                    round(perf_counter() - start, 1),
                    flush=True,
                )
    a.features = x
    return a


def prepare():
    set_num_threads(6)
    HOME.mkdir(exist_ok=True, parents=True)
    for name in ("prices", "risk", "news", "opening"):
        record = read(raw.FOLDER / f"source_{name}.json")
        assert record["completed"] == record["required"] and not record["failed"]
    sessions = read(raw.FOLDER / "calendar.json")
    days = np.asarray([d for d in sessions if d >= raw.FIRST])
    master = universe(days)
    st, special, halted = risks.population(days, master)
    block, report = risks.masks(days, np.asarray(master.index, dtype="U9"))
    print("risk", report["years"], flush=True)
    q, market = load(days, master, st)
    a, excess, usable, adj = arrays(days, master, q, market, special, halted, block)
    features(a, q, excess, usable, adj)
    root = HOME / "fields.npz"
    market.to_csv(HOME / "market.csv", index=False)
    np.savez_compressed(root, **{k: v for k, v in vars(a).items() if k != "market"})
    put(
        HOME / "manifest.json",
        dict(
            start=START,
            last=raw.END,
            fields=digest(root),
            calendar=digest(raw.FOLDER / "calendar.json"),
            market=digest(HOME / "market.csv"),
            risk=digest(HOME / "masks.npz"),
            derived_sentiment=True,
        ),
    )
    print("complete", root.stat().st_size, flush=True)


def historical():
    manifest = read(HOME / "manifest.json")
    assert (
        digest(HOME / "fields.npz") == manifest["fields"]
        and digest(HOME / "market.csv") == manifest["market"]
    )
    m = pd.read_csv(HOME / "market.csv", dtype={"day": str})
    with np.load(HOME / "fields.npz", allow_pickle=False) as z:
        data = {}
        for k in z.files:
            value = z[k]
            data[k] = value.item() if value.ndim == 0 else value
    ctx = SimpleNamespace(market=m, **data)
    assert ctx.n == len(ctx.days) == len(m) and np.array_equal(m.day, ctx.days)
    return ctx


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.parse_args()
    prepare()
