"""Collect a separate, frozen 261-session warmup for the 2022 V7 boundary."""
from __future__ import annotations

import argparse
import math
import pickle
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from datahub.pickle_io import write_pickle
from datahub.fund_prices import adjust_fund_prices
from datahub.rate_limit import get_pro
from research.rebuild import v7_ma_exit as frozen
from engine.v7_index import SSE_PKL


ROOT = frozen.ROOT
OUT = ROOT / "data/backtest/v7_prehistory_20220104"
ETF = ROOT / "data/etf/industry_etf_qfq_20261204.pkl"
CONCEPT = ROOT / "data/ths/concept_daily.pkl"
PRICE = ["open", "high", "low", "close", "pre_close"]
FIRST = "20220104"


def calendar(pro):
    frame = pro.trade_cal(exchange="SSE", start_date="20200901", end_date="20211231")
    days = sorted(set(frame.loc[frame["is_open"] == 1, "cal_date"].astype(str)))[-261:]
    if len(days) != 261 or days[-1] != "20211231" or not days[0].startswith("2020"):
        raise ValueError("Incomplete pre-2022 session calendar")
    return days


def daily_slice(pro, day, folder):
    path = folder / (day + ".pkl")
    if path.exists():
        return
    common = dict(trade_date=day, limit=6000)
    prices = pro.daily(**common, fields="trade_date,ts_code,open,high,low,close,pre_close,pct_chg,amount")
    basic = pro.daily_basic(**common, fields="trade_date,ts_code,turnover_rate,circ_mv")
    factors = pro.adj_factor(**common, fields="trade_date,ts_code,adj_factor")
    for frame in (prices, basic, factors):
        if (frame is None or frame.empty or len(frame) >= 6000 or frame.ts_code.duplicated().any()
                or set(frame.trade_date.astype(str)) != {day}):
            raise ValueError(f"Invalid stock cross-section {day}")
    frame = prices.set_index("ts_code").drop(columns="trade_date")
    frame = frame.join(basic.set_index("ts_code")[["turnover_rate", "circ_mv"]])
    frame = frame.join(factors.set_index("ts_code")[["adj_factor"]]).astype(float)
    if (frame[["open","high","low","close","amount"]].isna().any().any()
            or (frame[["open","high","low","close"]] <= 0).any().any()
            or (frame.amount < 0).any()):
        raise ValueError(f"Invalid OHLC or amount {day}")
    write_pickle(path, frame)


def collect():
    pro = get_pro()
    days = calendar(pro)
    folder = OUT / "raw"
    folder.mkdir(exist_ok=True, parents=True)
    print(f"Collecting {days[0]}–{days[-1]}, {len(days)} sessions", flush=True)
    with ThreadPoolExecutor(max_workers=6) as pool:
        for i, _ in enumerate(pool.map(lambda day: daily_slice(pro, day, folder), days), 1):
            if i % 40 == 0:
                print(f"Stock slices {i}/{len(days)}", flush=True)
    return days


def anchors():
    # Recover the actual frozen anchor, including securities that left the
    # market before December 2026. Same-day raw and frozen closes determine
    # the ratio, and the vendor's factor preserves its historical changes.
    adjusted_path = frozen.MARKET
    raw_path = adjusted_path.with_name(adjusted_path.name.replace("marketx_", "marketx_raw_", 1))
    with adjusted_path.open("rb") as fp:
        adjusted = pickle.load(fp)
    if min(adjusted) != FIRST:
        raise ValueError("Unexpected reference market starting date")
    first = {}
    for d in sorted(adjusted):
        for c, q in adjusted[d].items():
            if c not in first and q["close"] > 0:
                first[c] = (d, q["close"])
    del adjusted
    with raw_path.open("rb") as fp:
        raw = pickle.load(fp)
    ratios = {c: raw[d][c]["close"] / close for c, (d, close) in first.items()}
    del raw
    adj = ROOT / "data/adj/adj_factor.pkl"
    with adj.open("rb") as fp:
        factors = pickle.load(fp)
    refs = {c: factors[d][c] * ratios[c] for c, (d, _) in first.items() if factors.get(d, {}).get(c)}
    # Check against a separate, late reference date wherever both exist.
    latest = factors.get("20261204", {})
    exact = [c for c in refs.keys() & latest.keys()
             if math.isclose(refs[c], latest[c], rel_tol=1e-10, abs_tol=1e-12)]
    return refs, set(first), dict(reference_codes=len(refs), also_match_final_factor=len(exact),
                                 raw_sha256=frozen.digest(raw_path), factor_sha256=frozen.digest(adj))


def build_market(days):
    refs, later_universe, audit = anchors()
    folder = OUT / "raw"
    prefix_last = {}
    for day in days:
        series = pd.read_pickle(folder / (day + ".pkl")).adj_factor.dropna()
        prefix_last.update(series.to_dict())
    early_only = {c: f for c, f in prefix_last.items() if c not in later_universe}
    refs.update(early_only)
    usage = Counter()
    issues = Counter()
    missing_codes = set()
    main_missing_codes = set()
    market = {}
    for day in days:
        frame = pd.read_pickle(folder / (day + ".pkl"))
        ratio = frame.pop("adj_factor") / frame.index.map(refs).to_numpy(dtype=float)
        bad = ~np.isfinite(ratio) | (ratio <= 0)
        issues["stock_days_missing_adjustment"] += int(bad.sum())
        issues["stock_days_missing_turnover"] += int(frame.turnover_rate.isna().sum())
        issues["stock_days_missing_previous_close"] += int(frame.pre_close.isna().sum())
        missing_codes.update(frame.index[bad])
        main = frame.index.str.startswith(("000","001","002","003","600","601","603","605"))
        main_missing_codes.update(frame.index[bad & main])
        usage["main_stock_days"] += int(main.sum())
        usage["all_stock_days"] += len(frame)
        frame[PRICE] = frame[PRICE].mul(ratio.where(~bad), axis=0)
        market[day] = frame.to_dict("index")
    write_pickle(OUT / "market.pkl", market)
    return dict(**usage, **issues, **audit, early_only_anchor_codes=sorted(early_only),
                missing_adjustment_codes=sorted(missing_codes), main_missing_adjustment_codes=sorted(main_missing_codes))


def build_index(pro, days):
    frame = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1])
    fields = ["open","high","low","close","amount"]
    quotes = frame.set_index("trade_date").sort_index()[fields]
    if list(quotes.index) != days or not np.isfinite(quotes.to_numpy()).all():
        raise ValueError("SSE warmup calendar or values differ")
    existing = pickle.loads(SSE_PKL.read_bytes())
    write_pickle(OUT / "index.pkl", quotes.astype(float).to_dict("index") | existing)
    return dict(prefix=len(days), retained_existing=len(existing), input_sha256=frozen.digest(SSE_PKL))


def extend_fund(pro, quote, days):
    code = quote["code"]
    kwargs = dict(ts_code=code, start_date=days[0], end_date=FIRST)
    bars = pro.fund_daily(**kwargs)
    if bars is None:
        raise RuntimeError(f"ETF request failed {code}")
    if bars.empty:
        if quote["dates"][0] <= FIRST:
            raise ValueError(f"ETF missing expected boundary {code}")
        return {}, 0.
    factors = pro.fund_adj(**kwargs).set_index("trade_date").adj_factor
    prices = adjust_fund_prices(bars.set_index("trade_date"), factors, quote["adj_factor"][-1])
    error = 0.
    if FIRST in prices.index and quote["dates"][0] == FIRST:
        error = max(abs(prices.at[FIRST, f] - quote[f][0]) for f in PRICE[:-1])
        if error > 1e-6:
            raise ValueError(f"ETF anchor differs at boundary for {code}: {error:g}")
    prefix = prices.loc[prices.index < FIRST]
    if not set(prefix.index) <= set(days):
        raise ValueError(f"ETF outside market calendar {code}")
    data = {k: prefix[k].astype(float).tolist() for k in ("open","high","low","close","amount")}
    data.update(dates=prefix.index.tolist(), pct=prefix.pct_chg.astype(float).tolist(),
                adj_factor=factors.reindex(prefix.index).astype(float).tolist())
    return data, error


def build_etfs(pro, days):
    sectors = pickle.loads(ETF.read_bytes())
    quotes = {q["code"]: q for q in sectors.values()}
    with ThreadPoolExecutor(max_workers=4) as pool:
        extensions = dict(zip(quotes, pool.map(lambda q: extend_fund(pro, q, days), quotes.values()), strict=True))
    for q in sectors.values():
        prefix, _ = extensions[q["code"]]
        for k, v in prefix.items():
            q[k] = v + q[k]
    write_pickle(OUT / "industry_etf.pkl", sectors)
    return dict(sectors=len(sectors), funds=len(quotes),
                prefix_days={c:len(p.get("dates", [])) for c,(p,_) in extensions.items()},
                max_boundary_error=max(e for _,e in extensions.values()))


def build_concepts(pro, days):
    concepts = pickle.loads(CONCEPT.read_bytes())
    def extend(q):
        code = q["code"]
        frame = pro.ths_daily(ts_code=code, start_date=days[0], end_date=FIRST)
        if frame is None:
            raise RuntimeError(f"Concept quote request failed {code}")
        if frame.empty:
            if q["dates"][0] <= FIRST:
                raise ValueError(f"Absent known concept at boundary {code}")
            return 0, None, 0
        series = frame.set_index("trade_date").sort_index().close.astype(float)
        if not series.index.is_unique or not np.isfinite(series).all() or (series <= 0).any():
            raise ValueError(f"Invalid concept prices for {code}")
        error = abs(series[FIRST]-q["close"][0]) if FIRST in series and q["dates"][0] == FIRST else None
        prefix = series.loc[series.index < FIRST]
        outside = ~prefix.index.isin(days)
        prefix = prefix.loc[~outside]
        if q["pct"] or q["amount"]:
            raise ValueError("Concept schema changed: resolve extra daily metrics before prepending")
        q["dates"] = prefix.index.tolist() + q["dates"]
        q["close"] = prefix.tolist() + q["close"]
        return len(prefix), error, int(outside.sum())
    with ThreadPoolExecutor(max_workers=4) as pool:
        stats = dict(zip(concepts, pool.map(extend, concepts.values()), strict=True))
    write_pickle(OUT / "concept.pkl", concepts)
    return dict(series=len(concepts), input_sha256=frozen.digest(CONCEPT),
                prefix_days={name:n for name,(n,_,_) in stats.items()},
                off_calendar_observations={name:n for name,(_,_,n) in stats.items() if n},
                boundary_close_difference={name:e for name,(_,e,_) in stats.items() if e is not None and e > 1e-7})


def publish(days):
    pro = get_pro()
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {name:pool.submit(fn, pro, days) for name,fn in (
            ("index", build_index), ("funds", build_etfs), ("concepts", build_concepts))}
        audit = {name:job.result() for name,job in jobs.items()}
    audit["stock"] = build_market(days)
    files = {name:frozen.digest(OUT/name) for name in ("market.pkl","industry_etf.pkl","concept.pkl","index.pkl")}
    manifest = dict(prefix_start=days[0], prefix_end=days[-1], market_sessions=len(days),
                    base_sha256=dict(market=frozen.digest(frozen.MARKET),industry_etf=frozen.digest(ETF)),
                    files=files, audit=audit)
    frozen.f.save(OUT/"manifest.json", manifest)
    print(f"Verified warmup published to {OUT}", flush=True)


def verify():
    from research.rebuild.topdown_v9 import verified_prehistory
    manifest = verified_prehistory(OUT, frozen.MARKET, ETF)
    pro = get_pro()
    days = calendar(pro)
    # Independently compare the published prefix to the provider's raw close
    # and its old/frozen-end factors, wherever the final factor is available.
    ref = pro.adj_factor(trade_date="20261204", fields="ts_code,adj_factor", limit=7000).set_index("ts_code").adj_factor
    with (OUT/"market.pkl").open("rb") as stream:
        market = pickle.load(stream)
    if sorted(market) != days:
        raise ValueError("Released market prefix is missing trading sessions")
    checks = {}
    for day in (days[0], days[len(days)//2], days[-1]):
        actual = pd.DataFrame.from_dict(market[day], orient="index")
        raw = pro.daily(trade_date=day, fields="ts_code,open,high,low,close,amount", limit=6000).set_index("ts_code")
        factors = pro.adj_factor(trade_date=day, fields="ts_code,adj_factor", limit=6000).set_index("ts_code").adj_factor
        codes = actual.index.intersection(raw.index).intersection(ref.index).intersection(factors.index)
        cols = ["open","high","low","close"]
        predicted = raw.loc[codes,cols].mul(factors[codes]/ref[codes], axis=0)
        max_diff = np.abs(predicted - actual.loc[codes,cols]).to_numpy().max()
        if max_diff > 1e-7 or not np.array_equal(actual.loc[codes,"amount"], raw.loc[codes,"amount"]):
            raise ValueError(f"Independent OHLC/amount check failed on {day}: {max_diff}")
        checks[day] = dict(codes=len(codes), max_ohlc_difference=float(max_diff))
    del market
    for source, name in ((ETF,"industry_etf.pkl"), (CONCEPT,"concept.pkl")):
        original = pickle.loads(source.read_bytes())
        extended = pickle.loads((OUT/name).read_bytes())
        if original.keys() != extended.keys():
            raise ValueError(f"Series catalog differs for {name}")
        for group, record in original.items():
            combined = extended[group]
            if combined["dates"] != sorted(set(combined["dates"])):
                raise ValueError(f"Invalid dates for {group}")
            for key, old in record.items():
                new = combined[key]
                if isinstance(old,list) and old:
                    new = new[-len(old):]
                if new != old:
                    raise ValueError(f"Previously known {group}/{key} differs")
    original = pickle.loads(SSE_PKL.read_bytes())
    extended = pickle.loads((OUT/"index.pkl").read_bytes())
    if any(extended[d] != row for d,row in original.items()):
        raise ValueError("Historical SSE values changed")
    frozen.f.save(OUT/"verification.json", dict(days=len(days), independent_prices=checks,
                  original_inputs_preserved=True, files=manifest["files"]))
    print(checks, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("collect","publish","run","verify"))
    action = parser.parse_args().action
    if action == "verify":
        verify()
    elif action == "collect":
        collect()
    else:
        dates = collect() if action == "run" else calendar(get_pro())
        publish(dates)
        verify()
