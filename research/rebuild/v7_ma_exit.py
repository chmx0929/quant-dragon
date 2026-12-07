"""Research-only exit ablations and moving-average rules for the frozen train_net entry/exit path."""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import pickle
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from config.fees import report_roundtrip_pct
from engine.v7_execution import PriceScale, sell_price
from engine.v7_exit import quote_price
from engine.v7_limits import DailyPriceBounds
from engine.v7_universe import load_master, stock_name
from research.rebuild import v7_frontier as f
from scripts.v7_nav import build_nav

ROOT = f.ROOT
OUT = ROOT / "reports/v7_alignment/exit"
BASE = OUT / "baseline_train_net.json"
MARKET = ROOT / "data/backtest/cache/marketx_20220104_20261204.pkl"
MARKET_SHA = "7a592b629ff5424695dd410c83acfbbd28c3c6884c6e5e5e063c896258ebcf12"
TAPE = ROOT / "reports/v7_alignment/entry/tape.json"
RULES = ("market_break", "stock_break_ma5", "stock_dump", "sector_weak", "sector_dump", "sector_drop")
WINDOWS = ((3, 7, 20), (5, 10, 20), (5, 20, 60), (10, 30, 60))
PERIODS = {"train": ("20220101", "20241231"), "2025": ("20250101", "20251231"),
           "2026": ("20260101", "20261204"), "full": ("20220101", "20261204")}


def profiles():
    result = {"base": dict(drop=[], scope=[], trigger="", periods=[])}
    for size in range(1, len(RULES) + 1):
        for off in itertools.combinations(RULES, size):
            result["off_" + "_".join(off)] = dict(drop=list(off), scope=[], trigger="", periods=[])
    for periods, scope, trigger, replace in itertools.product(
            WINDOWS, (("stock",), ("sector",), ("stock", "sector")), ("bear", "lost_bull"), (False, True)):
        name = "_".join([*scope, trigger, "-".join(map(str, periods)), "replace" if replace else "add"])
        drop = [r for s, r in (("stock", "stock_break_ma5"), ("sector", "sector_weak")) if s in scope and replace]
        result[name] = dict(drop=drop, scope=list(scope), trigger=trigger, periods=list(periods))
    return result


def digest(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def validate(base):
    expected = dict(exit_ma=5, disable_sell_rules="stock_break", market_ma=7, market_gate="entry-off",
                    stop_loss=0, hold_if_profit_above=-1, take_profit=0, trail_give=0, max_hold=0,
                    intraday_stop=0, exit_at_next_open=1, sec_weak_days=2, no_sec_weak=0, no_sector_exit=0,
                    exit_mode="all", sent_lag=1, dump_vol_mult=1.5, exit_sec_drop=-2.5, sent_hold=95)
    if (any(base["meta"]["params"][k] != v for k, v in expected.items()) or base["n"] != 136
            or os.environ.get("ENTRY_MODE", "open") != "open"):
        raise ValueError("study requires frozen train_net execution and its 136 closed trades")


def indicators(closes, periods):
    series = pd.Series(closes, dtype=float).replace([np.inf, -np.inf], np.nan)
    # Each window includes the current close and requires every trading day's finite price.
    means = [series.rolling(n, min_periods=n).mean().to_numpy() for n in periods]
    s, m, l = means
    finite = np.isfinite(s) & np.isfinite(m) & np.isfinite(l)
    bull = finite & (s > m) & (m > l)
    return {"bear": finite & (s < m) & (m < l),
            "lost_bull": finite & np.r_[False, bull[:-1]] & ~bull}


def tag(scope, p):
    return "_".join([scope, p["trigger"], *map(str, p["periods"])])


class OfficialExit:
    """Single-account direct verification inside topdown; all other switches stay at train_net."""
    def __init__(self, slug):
        self.slug = slug
        self.profile = profiles()[slug]
        self.cache = {}

    def decide(self, i, code, sector, stock_close, sector_close, ordinary, market, hold):
        p = self.profile
        hits = [r for r in ordinary if r not in p["drop"]]
        for scope, ident, cl in (("stock", code, stock_close), ("sector", sector, sector_close)):
            if scope not in p["scope"] or cl is None:
                continue
            key = (scope, ident)
            if key not in self.cache:
                self.cache[key] = indicators(cl, p["periods"])[p["trigger"]]
            if self.cache[key][i]:
                hits.append(tag(scope, p))
        if market and "market_break" not in p["drop"]:
            return ["market_break", *hits]
        return [] if hold else hits

    @staticmethod
    def reason(hits):
        if "market_break" in hits:
            return "大盘破MA7"
        return "板块卖点" if any(r.startswith("sector_") for r in hits) else "个股卖点"


def panel_path():
    return OUT / "panel.pkl"


def frozen_args(base, overrides):
    etf = ROOT / "data/etf/industry_etf_qfq_20261204.pkl"
    if digest(etf) != base["meta"]["industry_etf"]["sha256"]:
        raise ValueError("frozen sector ETF changed")
    if digest(MARKET) != MARKET_SHA:
        raise ValueError("frozen equity tape changed")
    meta = {**base["meta"], "industry_etf_cache": str(etf), "cache": str(MARKET)}
    return f.kernel_args({"meta": meta}, overrides)


def capture(base):
    from research.rebuild import topdown_v9
    def write(days, sec_close, sec_weak, sec_ret, sec_dump, icl, ima_gate, sentiment, industry):
        path = panel_path()
        data = dict(days=days, sec_close=sec_close, sec_weak=sec_weak, sec_ret=sec_ret, sec_dump=sec_dump,
                    index=icl, index_ma=ima_gate, sentiment=sentiment, industry=industry,
                    market_sha=digest(MARKET), base_sha=digest(BASE))
        temp = path.with_suffix(".tmp")
        with temp.open("wb") as out:
            pickle.dump(data, out, protocol=5)
        temp.replace(path)
    sys.argv = [str(f.KERNEL), *frozen_args(base, {})]
    return topdown_v9.main(exit_panel_writer=write)


def register(base):
    validate(base)
    f.save_frozen(OUT / "manifest.json", dict(base=base["meta"]["params"], base_sha256=digest(BASE),
                  profiles=profiles(), periods=PERIODS, selection="train net descending, train drawdown at most base, "
                  "at least 70% of base closed count and at least 30; then train win descending, name ascending. "
                  "2025 and 2026 are reported chronologically. No reselection.",
                  semantics="Aligned means include the close, require N finite consecutive market days. Bear: "
                  "short < middle < long. Lost bull: yesterday strict short > middle > long and today not, "
                  "both with all windows valid. Replace stock MA5 and/or sector two weak days respectively. "
                  "Market exit overrides sentiment. Other retained/new exits respect original sentiment suppression. "
                  "Pending sells remain until first eligible next open, including at the sample end."))

def prior_five(x):
    out = np.full(len(x), np.nan)
    if len(x) > 5:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            out[5:] = np.nanmean(np.lib.stride_tricks.sliding_window_view(x, 5)[:-1], axis=1)
    return out


def generate(base, tape_file, out):
    from collections import defaultdict
    from time import perf_counter
    start = perf_counter()
    with panel_path().open("rb") as handle:
        p = pickle.load(handle)
    if p["market_sha"] != digest(MARKET) or p["base_sha"] != digest(BASE):
        raise ValueError("market or baseline changed, capture again")
    if p["industry"]["sha256"] != base["meta"]["industry_etf"]["sha256"]:
        raise ValueError("industry mismatch")
    with MARKET.open("rb") as handle:
        market = pickle.load(handle)
    tape = f.read(tape_file)
    if tape.get("missing_bounds"):
        raise ValueError("missing entry bounds")
    broad = tape_file.resolve() == TAPE.resolve()
    if broad and (tape["cache_sha256"] != MARKET_SHA or tape["industry_etf"] != p["industry"]["sha256"]):
        raise ValueError("buy and sell research require the same stock and sector snapshots")
    all_lots = tape["closed"] + tape["open"]
    groups = defaultdict(list)
    observed_rr = {(r["buy_day"], r["code"]): r.get("rr") for r in tape["rows"]}
    if len({(lot["d"], lot["c"]) for lot in all_lots}) != len(all_lots):
        raise ValueError("duplicate filled entry in source tape")
    for lot in all_lots:
        groups[lot["c"], lot["sector"]].append(lot)
    days = p["days"]
    index = {d: i for i, d in enumerate(days)}
    n = len(days)
    params = base["meta"]["params"]
    master = load_master(days[-1])
    bounds = DailyPriceBounds(days[0], days[-1])
    scale = PriceScale(MARKET, ROOT / "data/adj/adj_factor.pkl")
    @lru_cache(maxsize=None)
    def next_fill(code, i):
        for j in range(i + 1, n):
            day = days[j]
            quote = bounds.quote(code, day, market[day].get(code))
            price = sell_price(quote, code=code, date=day, name=stock_name(master, code, day), scale=scale(code, day))
            if price is not None:
                return day, price
        return None

    market_hit = p["index"] < p["index_ma"]
    lagged = np.array([p["sentiment"].get(days[max(0, i-1)], -1) for i in range(n)])
    lock = (p["index"] >= p["index_ma"]) & (lagged > params["sent_hold"])
    specs = profiles()
    outcome = {name: {} for name in specs}
    false = np.zeros(n, dtype=bool)
    @lru_cache(maxsize=None)
    def sector_ind(sec, w):
        return indicators(p["sec_close"][sec], w) if sec in p["sec_close"] else {"bear": false, "lost_bull": false}
    for (code, sec), lots in sorted(groups.items()):
        bars = [market[d].get(code) or {} for d in days]
        close = np.array([quote_price(bar) for bar in bars])
        raw_close = np.array([float(bar.get("close") or np.nan) for bar in bars])
        pct = np.array([bar.get("pct_chg") for bar in bars], dtype=float)
        amount = np.array([float(bar.get("amount") or np.nan) * 1000 for bar in bars])
        ma5 = prior_five(close)
        mean_amt = prior_five(amount)
        bits = {"market_break": market_hit, "stock_break_ma5": close < ma5,
                "stock_dump": np.isfinite(close) & (pct < 0) & (mean_amt > 0) & (amount > params["dump_vol_mult"] * mean_amt),
                "sector_weak": p["sec_weak"][sec] >= params["sec_weak_days"] if sec in p["sec_weak"] else false,
                "sector_dump": p["sec_dump"].get(sec, false),
                "sector_drop": p["sec_ret"][sec]*100 < params["exit_sec_drop"] if sec in p["sec_ret"] else false}
        for w in WINDOWS:
            for scope, values in (("sector", sector_ind(sec, w)), ("stock", indicators(raw_close, w))):
                for kind, signal in values.items():
                    bits[tag(scope, {"trigger": kind, "periods": w})] = signal
        finite_marks = np.flatnonzero(np.isfinite(raw_close))
        for name, spec in specs.items():
            regular = [r for r in RULES[1:] if r not in spec["drop"]] + [tag(s, spec) for s in spec["scope"]]
            flags = np.logical_or.reduce([bits[r] for r in regular]) & ~lock if regular else np.zeros(n, dtype=bool)
            market_enabled = "market_break" not in spec["drop"]
            if market_enabled:
                flags |= market_hit
            signal_indices = np.flatnonzero(flags)
            for lot in lots:
                day, entry = lot["d"], lot["entry_px"]
                loc = signal_indices.searchsorted(index[day])
                signal = int(signal_indices[loc]) if loc < len(signal_indices) else None
                hit = [] if signal is None else (["market_break"] if market_enabled and market_hit[signal] else []) + [
                    r for r in regular if bits[r][signal]]
                fill = next_fill(code, signal) if signal is not None else None
                t = dict(c=code, d=day, t=lot["t"], sector=sec, entry_px=entry,
                         exit_signal_date=days[signal] if signal is not None else None, exit_rules=hit)
                if fill:
                    x, px = fill
                    t.update(x=x, exit_px=px, ret=round((px/entry-1)*100, 3), exit_time="09:30",
                             why=OfficialExit.reason(hit), weight=1., rr=lot.get("rr", observed_rr.get((day, code))))
                else:
                    mark = finite_marks[-1] if len(finite_marks) and finite_marks[-1] >= index[day] else None
                    t.update(mark_date=days[mark] if mark is not None else day,
                             mark_px=raw_close[mark] if mark is not None else entry)
                outcome[name][day, code] = t
    if bounds.missing:
        raise ValueError(f"missing exit bounds: {sorted(bounds.missing)[:10]}")
    # Broad tapes can include new entry types. The author's base orders preserve all admission filters.
    order_file = tape_file.parent / "orders.json"
    tape_sha = digest(tape_file)
    if broad:
        order_book = f.read(order_file)
        if order_book["tape_sha256"] != tape_sha:
            raise ValueError("entry orders do not belong to the same candidate tape")
        orders = [tuple(o) for o in order_book["orders"]["base__any__any"]]
    else:
        orders = f.day_orders(tape["rows"], params)
    results, execution = {}, {}
    for name, lookup in outcome.items():
        closed, opened = f.replay(orders, lookup)
        if name == "base":
            for label, actual, expected in (("trades", closed, base["trades"]), ("open", opened, base["open_positions"])):
                if actual != expected:
                    bad = next(((a, b) for a, b in zip(actual, expected) if a != b), None)
                    raise ValueError(f"正式账户不一致 {label} {len(actual)}/{len(expected)} {bad}")
        cost = report_roundtrip_pct(base)
        # Full precision daily net NAV carries open holdings and includes actual entry and exit costs.
        nav = build_nav(closed, market, open_positions=opened, cost_pct=cost, start=days[0], end=days[-1], curve_decimals=12)
        results[name] = f.periods(nav, closed, cost, PERIODS)
        results[name]["open_positions"] = len(opened)
        delayed, gaps = [], []
        for t in closed:
            signal = t["exit_signal_date"]
            first_day = days[index[signal] + 1]
            prev = quote_price(market[signal].get(t["c"]))
            next_open = quote_price(market[first_day].get(t["c"]), "open")
            if np.isfinite(prev) and np.isfinite(next_open):
                gaps.append((next_open / prev - 1) * 100)
            if t["x"] > first_day:
                delayed.append(dict(code=t["c"], signal=signal, first_open=first_day, fill=t["x"],
                                    open_attempts_before_fill=index[t["x"]]-index[first_day]))
        execution[name] = dict(queued_on_entry_day=sum(t["exit_signal_date"] == t["d"] for t in closed+opened),
                               same_open_rotations=len({t["x"] for t in closed} & {t["d"] for t in closed+opened}),
                               delayed=delayed, overnight_gap_n=len(gaps),
                               mean_next_open_gap_pct=round(float(np.mean(gaps)), 5) if gaps else None,
                               open_positions=opened)
        ordered = sorted(lookup.values(), key=lambda t: (t.get("x", days[-1]), t["d"], t["c"]))
        if name == "base" and broad:
            source = {(t["d"], t["c"]): t for t in all_lots}
            for key, t in lookup.items():
                for field in ("c","d","t","sector","entry_px","x","exit_px","exit_signal_date","exit_rules","mark_px","mark_date"):
                    if t.get(field) != source[key].get(field):
                        raise ValueError(f"正式独立持仓不一致 {key} {field}: {t.get(field)} != {source[key].get(field)}")
        f.save(out / "lots" / f"{name}.json", {"closed": [t for t in ordered if "x" in t],
                                               "open": [t for t in ordered if "x" not in t]})
    ctrl = results["base"]["train"]
    eligible = [k for k in specs if results[k]["train"]["n"] >= max(30, .7*ctrl["n"])
                and results[k]["train"]["dd"] <= ctrl["dd"]]
    winner = min(eligible, key=lambda k: (-results[k]["train"]["net"], -results[k]["train"]["win"], k))
    report = dict(baseline="base", train_selected=winner, results=results, execution=execution,
                  source_tape_sha256=tape_sha, source_orders_sha256=digest(order_file) if broad else None,
                  base_sha256=digest(BASE), market_sha256=p["market_sha"],
                  industry_sha256=p["industry"]["sha256"], lot_count=len(all_lots), order_count=len(orders),
                  missing_price_bounds=sorted(bounds.missing), elapsed_s=round(perf_counter()-start, 1))
    f.save(out / "results.json", report)
    print(json.dumps({"winner": winner, "base": results["base"], "selected": results[winner],
                      "lot_count": len(all_lots), "profiles": len(specs)}, ensure_ascii=False), flush=True)


def verify():
    result = f.read(OUT / "results.json")
    slug = result["train_selected"]
    direct = f.read(OUT / "direct_train.json")
    if direct["meta"]["research_exit_profile"] != dict(slug=slug, **profiles()[slug]):
        raise ValueError("direct account must use the frozen training selection")
    book = TAPE.parent / "orders.json"
    if result["source_orders_sha256"] != digest(book):
        raise ValueError("orders changed after the study")
    orders = f.read(book)["orders"]["base__any__any"]
    lots_file = OUT / "lots" / f"{slug}.json"
    batch = f.read(lots_file)
    lookup = {(t["d"], t["c"]): t for t in batch["closed"] + batch["open"]}
    closed, opened = f.replay(orders, lookup)
    if (closed, opened) != (direct["trades"], direct["open_positions"]):
        raise ValueError("direct and fast accounts disagree on training selection")
    proof = dict(profile=slug, all_trade_fields_equal=True, all_open_fields_equal=True,
                 closed=len(closed), open=len(opened), direct_sha256=digest(OUT / "direct_train.json"),
                 lot_sha256=digest(lots_file), orderbook_sha256=digest(book))
    f.save(OUT / "verification.json", proof)
    print(json.dumps(proof))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("capture", "generate", "direct", "verify"))
    parser.add_argument("--profile", default="base", choices=profiles())
    parser.add_argument("--tape", type=Path, default=TAPE)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    base = f.read(BASE)
    register(base)
    if args.action == "capture":
        return capture(base)
    if args.action == "generate":
        return generate(base, args.tape, args.out or OUT)
    if args.action == "verify":
        return verify()
    if not args.out:
        parser.error("direct requires --out")
    from research.rebuild import topdown_v9
    sys.argv = [str(f.KERNEL), *frozen_args(base, {"out": str(args.out)})]
    return topdown_v9.main(exit_study=OfficialExit(args.profile))

if __name__ == "__main__":
    main()
