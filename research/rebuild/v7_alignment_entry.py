"""Evaluate entry alignment before candidate ranking using the V7 execution engine.

Commands: python -m research.rebuild.v7_alignment_entry tape | scan
          python -m research.rebuild.v7_alignment_entry direct --profile base__any__any --out PATH
All windows end on the session before the signal close. Unknown alignment fails every
restricted profile, including nonbear. Unrestricted profiles admit missing windows.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import pickle
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from research.rebuild import v7_frontier as core
from scripts.v7_nav import build_nav

OUT = ROOT / "reports/v7_alignment/entry"
BASE = ROOT / "reports/v7_frontier/exhaustive_direct/train_net.json"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261204.pkl"
CACHE_SHA = "7a592b629ff5424695dd410c83acfbbd28c3c6884c6e5e5e063c896258ebcf12"
WINDOWS = {"5_20_60": (5, 20, 60), "7_28_56": (7, 28, 56), "10_30_60": (10, 30, 60)}
STATES = {"any": (None, None)} | {
    f"{mode}_{w}": (w, mode) for w in WINDOWS for mode in ("bull", "bear", "nonbear")}
RULES = {
    "base": {}, "no_stock_ma28": {"entry_ma28": 0}, "no_concept": {"concept_mode": 0},
    "no_sector_align": {"align_mode": 0}, "no_sector_ret5": {"min_sec_ret5": -99.},
    "no_tail": {"tail30_max": -1.}, "loose_break_vol": {"pct_b": 5.5, "vol_b": 1.0},
    "loose_amt_market": {"min_amt": 100e6, "min_limit_up": 45, "sent_min": 35},
    "strong_sector": {"min_sec_ret5": 3.5}, "no_bull_gates": {"concept_mode": 0, "align_mode": 0},
    "no_ma28_tail": {"entry_ma28": 0, "tail30_max": -1.},
    "no_ma28_bull_gates": {"entry_ma28": 0, "align_mode": 0, "concept_mode": 0},
    "no_limit": {"min_limit_up": 0}, "no_sent": {"sent_min": -99},
    "no_turnover_cap": {"turn_ratio_max": 1e9}, "amount100": {"min_amt": 100e6},
    "break55": {"pct_b": 5.5}, "vol10": {"vol_b": 1.0},
    "loose_break_no_ret5": {"pct_b": 5.5, "vol_b": 1.0, "min_sec_ret5": -99.},
}
MA_RULES = tuple(RULES)
# Every subset of these eight deletions is additionally tested with unrestricted alignment.
DELETIONS = {k: RULES[k] for k in ("no_stock_ma28", "no_concept", "no_sector_align",
                                   "no_sector_ret5", "no_tail", "no_limit", "no_sent", "no_turnover_cap")}
for mask in range(1 << len(DELETIONS)):
    params = {k: v for bit, patch in enumerate(DELETIONS.values()) if mask & (1 << bit)
              for k, v in patch.items()}
    if params not in RULES.values():
        RULES[f"mask_{mask:02x}"] = params
BROAD = dict(entry_ma28=0, concept_mode=0, align_mode=0, min_sec_ret5=-99.,
             tail30_max=1e9, pct_b=5.5, vol_b=1., min_amt=100e6, min_limit_up=0, sent_min=-99,
             turn_ratio_max=1e9)
CONTROL = "base__any__any"


def alignment(history):
    """A strict complete-window state per horizon. At most 60 earlier trading days are required."""
    res = {}
    for name, (s, m, l) in WINDOWS.items():
        prior = history[-l:]
        if len(prior) < l or not np.all(np.isfinite(prior) & (prior > 0)):
            res[name] = None
            continue
        short, medium, long = prior[-s:].mean(), prior[-m:].mean(), prior.mean()
        res[name] = "bull" if short > medium > long else "bear" if short < medium < long else "mixed"
    return res


def allowed(states, name):
    if name == "any":
        return True
    window, wanted = STATES[name]
    state = states[window]
    if wanted == "nonbear":
        return state in ("bull", "mixed")
    return state == wanted


def profile_parts(name):
    rule, stock, industry = name.split("__")
    if rule not in RULES or stock not in STATES or industry not in STATES:
        raise ValueError(f"未知买点组合 {name}")
    return rule, stock, industry


class EntryFilter:
    def __init__(self, profile=None):
        self.profile = profile_parts(profile) if profile else None
        self.sectors = {}
        self.features = {}

    def __call__(self, i, code, sector, closes, sector_closes, *, above28, market_bull, sector_bull,
                 bull_count, turnover, prior_turnover):
        if self.profile and self.profile[1:] == ("any", "any"):
            return True
        key = (i, sector)
        if key not in self.sectors:
            self.sectors[key] = alignment(sector_closes[:i])
        industry = self.sectors[key]
        stock = alignment(closes[:i])
        if self.profile:
            return allowed(stock, self.profile[1]) and allowed(industry, self.profile[2])
        self.features = dict(stock=stock, industry=industry, sector=sector, above28=above28,
                             market_bull=market_bull, sector_bull=sector_bull, bull_count=int(bull_count),
                             turn_ratio=float(turnover/prior_turnover) if np.isfinite(turnover)
                             and np.isfinite(prior_turnover) and prior_turnover > 0 else None)
        return True


class Tape(core.CandidateStudy):
    def __init__(self, feature_filter, base):
        super().__init__("base")
        self.feature_filter = feature_filter
        self.base = base

    def record(self, *args, **kwargs):
        super().record(*args, **kwargs)
        row = self.rows[-1]
        row.update(self.feature_filter.features)
        row["rr"] = self.pending[-1]["rr"]
        if not math.isfinite(row["sector_ret5"]):
            row["sector_ret5"] = None

    def finish(self, trades, open_positions, missing, industry_meta):
        if industry_meta["sha256"] != self.base["meta"]["industry_etf"]["sha256"] or missing:
            raise ValueError(f"核验行业数据或官方上下限失败 {sorted(missing)[:10]}")
        closed = [dict(c=t["code"], d=t["entry"], x=t["exit"], entry_px=t["entry_px"],
                       exit_px=t["exit_px"], exit_signal_date=t["exit_signal_date"], exit_rules=t["exit_rules"],
                       why=t["why"], exit_time=t["exit_time"], t=t["type"], sector=t["sector"],
                       weight=t["weight"], rr=t["rr"], ret=round(t["ret"]*100, 3)) for t in trades]
        core.save(OUT/"tape.json", dict(rows=self.rows, closed=closed, open=open_positions,
                  industry_etf=industry_meta["sha256"], missing_bounds=sorted(missing),
                  broad=BROAD, windows=WINDOWS, cache=CACHE.name, cache_sha256=CACHE_SHA,
                  base_sha256=hashlib.sha256(BASE.read_bytes()).hexdigest()))


def run_kernel(profile, out=None, overrides=None, sell_profile="base"):
    from research.rebuild import topdown_v9
    base = core.read(BASE)
    with CACHE.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != CACHE_SHA:
            raise ValueError("12/04 股票收盘快照已改变")
    base["meta"]["cache"] = str(CACHE)
    if (base["meta"]["params"]["sent_min"] != 40 or os.environ.get("ENTRY_MODE", "open") != "open"):
        raise ValueError("需要 train_net 及正常开盘撮合")
    filt = EntryFilter(profile)
    runner = None if profile else Tape(filt, base)
    patch = RULES[filt.profile[0]] if profile else BROAD
    sys.argv = [str(core.KERNEL), *core.kernel_args(base, patch | (overrides or {}))]
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        sys.argv += ["--out", str(out)]
    sell_study = None
    if sell_profile != "base":
        from research.rebuild.v7_ma_exit import OfficialExit
        sell_study = OfficialExit(sell_profile)
    topdown_v9.main(candidate_study=runner, entry_filter=filt, exit_study=sell_study)
    if out is not None:
        official = core.read(out)
        official["meta"]["alignment_study"] = dict(entry=profile, sell=sell_profile,
                windows=WINDOWS, cache_sha256=CACHE_SHA, additional_overrides=overrides or {})
        core.save(out, official)


def qualifies(r, p):
    if p["turn_ratio_max"] < 1e8 and (r["turn_ratio"] is None or r["turn_ratio"] > p["turn_ratio_max"]):
        return False
    if p["entry_ma28"] and not r["above28"]:
        return False
    if r["market_bull"] and ((p["align_mode"] and not r["sector_bull"])
                             or (p["concept_mode"] and not r["bull_count"])):
        return False
    if p["min_sec_ret5"] > -90 and (r["sector_ret5"] is None or r["sector_ret5"] < p["min_sec_ret5"]):
        return False
    from engine.v7_universe import entry_blocks
    if p["tail30_max"] >= 0 and (r["tail"] is None or not np.isfinite(r["tail"]) or r["tail"] > p["tail30_max"]):
        return False
    return (r["pct"] > p["pct_b"] and r["amount"] > p["vol_b"] * r["mean_amount"]
            and r["amount"] >= p["min_amt"]
            and not any(entry_blocks(r["sentiment"], r["limit_up"], sent_min=p["sent_min"],
                                     min_limit_up=p["min_limit_up"])))


def prepare_orders(base, tape):
    profiles, orders = {}, {}
    for rule, patch in RULES.items():
        # Stable sort preserves kernel visitation order on exactly equal official rank keys.
        params = base["meta"]["params"] | patch
        rows = sorted((r for r in tape["rows"] if qualifies(r, params)),
                      key=lambda r: r["rank"], reverse=True)
        pairs = itertools.product(STATES, repeat=2) if rule in MA_RULES else [("any", "any")]
        for stock, sector in pairs:
            slug = "__".join((rule, stock, sector))
            selected = {}
            for r in rows:
                if r["buy_day"] not in selected and allowed(r["stock"], stock) and allowed(r["industry"], sector):
                    selected[r["buy_day"]] = r["code"]
            profiles[slug] = dict(params=patch, stock=stock, industry=sector)
            orders[slug] = sorted(selected.items())
    output = dict(profiles=profiles, orders=orders, control=CONTROL, tape_sha256=hashlib.sha256(
        (OUT/"tape.json").read_bytes()).hexdigest())
    core.save(OUT/"orders.json", output)
    return orders


def scan():
    tape, base = core.read(OUT/"tape.json"), core.read(BASE)
    if (tape["base_sha256"] != hashlib.sha256(BASE.read_bytes()).hexdigest()
            or tape["cache_sha256"] != CACHE_SHA or tape["industry_etf"] != base["meta"]["industry_etf"]["sha256"]):
        raise ValueError("行情或基准指纹不一致")
    orders = prepare_orders(base, tape)
    lots = tape["closed"] + tape["open"]
    table = {(t["d"], t["c"]): t for t in lots}
    if len(table) != len(lots):
        raise ValueError("入场出现重复批次")
    annotations = core.compare_direct(CONTROL, base, core.replay(orders[CONTROL], table))
    direct_checks = {}
    for path in sorted(OUT.glob("direct_*.json")):
        trial = core.read(path)
        setting = trial["meta"].get("alignment_study", {})
        if setting.get("sell") != "base" or setting.get("additional_overrides"):
            continue
        slug = setting["entry"]
        closed, opened = core.replay(orders[slug], table)
        if trial["trades"] != closed or trial["open_positions"] != opened:
            raise ValueError(f"正式单账户与批次重放逐笔不符 {slug}")
        direct_checks[slug] = dict(file=path.name, n_closed=len(closed), n_open=len(opened))
    meta=base["meta"]
    with CACHE.open("rb") as f:
        market = pickle.load(f)
    start, end, cost = meta["start"], meta["end"], core.report_roundtrip_pct(base)
    windows = {"full": (start, end), "train": (start, "20241231"), "2025": ("20250101", "20251231"),
               "2026": ("20260101", end)}
    results, paths = {}, {}
    for slug, sequence in orders.items():
        closed, opened = core.replay(sequence, table)
        key = tuple((t["d"], t["c"]) for t in closed+opened)
        if key not in paths:
            nav = build_nav(closed, market, open_positions=opened, cost_pct=cost,
                            start=start, end=end, curve_decimals=None)
            paths[key] = dict(**core.periods(nav, closed, cost, windows), open_end=len(opened),
                              yearly=nav["net_by_year_pct"])
        results[slug] = paths[key]
    coverage = {scope: {w: dict(Counter(r[scope][w] or "missing" for r in tape["rows"]))
                        for w in WINDOWS} for scope in ("stock", "industry")}
    core.save(OUT/"results.json", dict(control=CONTROL, rules=RULES, windows=WINDOWS, ranges=windows,
              mask_bits=list(DELETIONS), crossed_with_alignment=MA_RULES,
              state_definition="信号日前连续完整正价窗口。bull=短>中>长；bear=短<中<长；"
                               "nonbear=有效窗口且非空头；any允许缺值。行业仍须站上自身MA7。",
              source=dict(base=BASE.relative_to(ROOT).as_posix(), market=CACHE.name,
                          market_sha256=CACHE_SHA, industry_etf_sha256=tape["industry_etf"]),
              n_profiles=len(results), unique_paths=len(paths), n_rows=len(tape["rows"]), n_lots=len(lots),
              signal_days=len({r["day"] for r in tape["rows"]}), alignment_counts=coverage,
              cost_roundtrip_pct=cost, verified_direct=CONTROL, additional_direct=direct_checks,
              legacy_ma5_annotation_differences=annotations,
              results=results))
    print(f"{len(results)} profiles, {len(paths)} unique paths; control {results[CONTROL]}",flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["tape", "scan", "direct"])
    parser.add_argument("--profile")
    parser.add_argument("--sell-profile", default="base")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--overrides-json", default="{}")
    args=parser.parse_args()
    if args.action=="direct":
        if not (args.profile and args.out):
            parser.error("direct requires --profile and --out")
        run_kernel(args.profile, args.out, json.loads(args.overrides_json), args.sell_profile)
    elif args.action=="tape":
        run_kernel(None)
    else:
        scan()
