"""只读取本机已有缓存，生成窄范围审计记录。无在线调用或正式账户写入。"""

from __future__ import annotations

import json
import pickle
from collections import defaultdict
from hashlib import sha256

import numpy as np
import pandas as pd

from . import design as d
from . import extended as ext
from . import publication as pub

DATA = d.HERE.parents[1] / "data"
PIN = "97768008be3851fce444516585f07893b7e9c36a9010079c4b1ea3af1b0b2a64"
FILE = d.HERE / "local_evidence.json"


class Plain(pickle.Unpickler):
    def find_class(self, *a):
        raise ValueError(a)


def plain(path):
    with path.open("rb") as f:
        return Plain(f).load()


def digest(obj):
    return sha256(
        json.dumps(
            obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def sample():
    base = ext.gather("nav", ["Q_KK_even"]).day.to_numpy(int)
    plans = ext.gather("plans", pub.TESTED)
    quotes = ext.gather("orders", pub.TESTED)
    q = (
        plans[plans.day < base[-1]][["day", "symbol"]]
        .drop_duplicates()
        .sort_values("day")
    )
    assert len(q) == 134 and q.day.is_unique and len(base) == 887
    assert q.symbol.str.fullmatch(r"(?:60[0135]\d{3}\.SH|00[0123]\d{3}\.SZ)").all()
    q["buy"] = base[base.searchsorted(q.day, side="right")]
    q["stop"] = (
        (pd.to_datetime(q.buy.astype(str)) + pd.Timedelta(days=30))
        .dt.strftime("%Y%m%d")
        .astype(int)
    )
    b = quotes[
        ["symbol", "day", "ref", "open", "high", "low", "upper", "floor"]
    ].drop_duplicates()
    assert not b.duplicated(["symbol", "day"]).any()
    return base, q, b.sort_values(["day", "symbol"])


def alerts(q):
    from online.a21337.risk import live_category

    share = plain(DATA / "risk/share_float.pkl")
    notices = plain(DATA / "risk/csrc_news.pkl")
    state = json.loads((DATA / "risk/state.json").read_bytes())
    assert (
        len(share) == state["share_float_events"]
        and len(notices) == state["csrc_events"]
    )
    symbols = set(q.symbol)
    all_ann = set(
        (int(day), sym, title) for day, sym, title in notices if sym in symbols
    )
    for end in ["20261130", "20261208"]:
        data = plain(DATA / ("alt/anns_20240102-" + end + ".pkl"))
        for day, news in data.items():
            for code in symbols.intersection(news):
                all_ann.update((int(day), code, title) for title in news[code])
        del data
    bycode = defaultdict(list)
    for date, code, title in sorted(all_ann):
        typ = live_category(title)
        if typ:
            bycode[code].append((date, typ, digest(title)))
    checks = []
    for row in q.itertuples():
        signal, code, buy = row.day, row.symbol, row.buy
        known = [
            (int(j["ann_date"]), int(j["float_date"]))
            for j in share
            if j["ts_code"] == code
            and j["ann_date"]
            and j["float_date"]
            and int(j["ann_date"]) <= buy
        ]
        hit = [(a, b) for a, b in known if signal < b <= row.stop]
        recent = int(
            (pd.Timestamp(str(buy)) - pd.Timedelta(days=60)).strftime("%Y%m%d")
        )
        news = [
            (day, t, token)
            for day, t, token in bycode[code]
            if day <= buy and (t != "unlock" or day >= recent)
        ]
        prior = max([b for a, b in known if b <= signal], default=0)
        checks.append(
            dict(
                day=signal,
                symbol=code,
                buy=buy,
                stop=row.stop,
                announced=sorted(known),
                hits=hit,
                prior=prior,
                titles=news,
            )
        )
    return checks


def quotescan(base, q, b):
    # 所有下过委托的证券日，另包含 134 个首名从拟买日起连续 25 个交易日的开盘缓存。
    grid = set((str(x.day), x.symbol) for x in b.itertuples())
    for x in q.itertuples():
        j = base.searchsorted(x.buy)
        grid.update((str(n), x.symbol) for n in base[j : j + 25])
    book = plain(DATA / "auction/auction_o.pkl")
    auction = []
    for day, symbol in sorted(grid):
        v = book.get(day, {}).get(symbol)
        if v:
            fields = [float(v[k]) for k in ["o", "h", "l", "c", "vol", "amt"]]
            if np.isfinite(fields).all():
                auction.append([int(day), symbol, *fields])
    del book
    susp = plain(DATA / "limit/price_bounds/suspensions_20220104_20261204.pkl")
    adj = plain(DATA / "adj/adj_factor.pkl")
    vals = []
    for symbol, g in b.groupby("symbol"):
        f = DATA / "limit/price_bounds" / (symbol + "_20220104_20261204.pkl")
        levels = plain(f) if f.is_file() else {}
        source = DATA / "daily" / (symbol.replace(".", "_") + ".json")
        ticks = (
            {str(i["trade_date"]): i for i in json.loads(source.read_bytes())}
            if source.exists()
            else {}
        )
        for day in g.day:
            day = str(day)
            bounds = levels.get(day)
            both = [] if not bounds else [round(float(x) * 100) for x in bounds]
            a = ticks.get(day)
            prices = (
                []
                if not a
                else [
                    round(float(a[k]) * 100)
                    for k in ("pre_close", "open", "high", "low", "close")
                ]
            )
            factor = adj.get(day, {}).get(symbol)
            vals.append([int(day), symbol, (day, symbol) in susp, both, prices, factor])
    return auction, sorted(vals)


def data():
    d.verify("SOURCE_PLAN.md", PIN)
    base, q, b = sample()
    records = alerts(q)
    auction, quotes = quotescan(base, q, b)
    block = dict(version=1, alerts=records, quotes=quotes, auction=auction)
    return (
        json.dumps(
            block,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def check():
    assert __debug__ and FILE.read_bytes().replace(b"\r\n", b"\n") == data()
    print("缓存复核一致。")


if __name__ == "__main__":
    check()
