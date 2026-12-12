"""Enumerate the dated V7 single-position study with counterfactual lots from the official kernel."""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import itertools
import json
import math
import os
import pickle
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from config.fees import report_roundtrip_pct  # noqa: E402
from scripts.v7_nav import build_nav  # noqa: E402

BASE = ROOT / "reports/v7_sector_comparison/fund_qfq_full/etf.json"
BASE_SHA = "04497da7e54b4bc47e541759027a271acf318f6855a34f2080773202568f6946"
OUT = ROOT / "reports/v7_frontier"
KERNEL = ROOT / "research/rebuild/topdown_v9.py"
TRAIN_END = "20241231"
ENTRY = {
    "base": {}, "pct55": {"pct_b": 5.5}, "pct65": {"pct_b": 6.5},
    "vol11": {"vol_b": 1.1}, "vol13": {"vol_b": 1.3},
    "tail075": {"tail30_max": .75}, "tail115": {"tail30_max": 1.15},
    "amt075": {"min_amt": 75e6}, "amt125": {"min_amt": 125e6},
    "pct55_vol13": {"pct_b": 5.5, "vol_b": 1.3}, "pct65_vol11": {"pct_b": 6.5, "vol_b": 1.1},
}
REGIME = {
    "base": {}, **{f"limit{n}": {"min_limit_up": n} for n in (30, 35, 45, 50)},
    **{k: {"min_sec_ret5": v} for k, v in (("sector2", 2), ("sector25", 2.5),
                                             ("sector35", 3.5), ("sector4", 4))},
    "sent30": {"sent_min": 30}, "sent40": {"sent_min": 40},
}
EXIT = {
    "base": {}, "dump14": {"dump_vol_mult": 1.4}, "dump16": {"dump_vol_mult": 1.6},
    "weak1": {"sec_weak_days": 1}, "weak3": {"sec_weak_days": 3},
    "drop20": {"exit_sec_drop": -2.0}, "drop30": {"exit_sec_drop": -3.0},
    "stockma5": {"disable_sell_rules": "stock_break", "exit_ma": 5},
    "stockma9": {"disable_sell_rules": "stock_break", "exit_ma": 9},
    "weak3_ma9": {"disable_sell_rules": "stock_break", "exit_ma": 9, "sec_weak_days": 3},
    "dump16_drop30": {"dump_vol_mult": 1.6, "exit_sec_drop": -3.0},
}
BROAD = dict(pct_b=5.5, vol_b=1.1, tail30_max=1.15, min_amt=75e6,
             min_sec_ret5=2, min_limit_up=30, sent_min=30)
GROUPS = (ENTRY, REGIME, EXIT)
CONTROL = ("base", "base", "base")


def read(path):
    data = path.read_bytes()
    if path == BASE and hashlib.sha256(data).hexdigest() != BASE_SHA:
        raise ValueError("131 笔研究基准指纹变化")
    return json.loads(data)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf8")
    os.replace(tmp, path)


def save_frozen(path, value):
    """Publish once. Preserve the bytes of an already verified research artifact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        tmp = Path(folder) / path.name
        save(tmp, value)
        try:
            os.link(tmp, path)
        except FileExistsError:
            if read(path) != read(tmp):
                raise ValueError(f"已冻结产物不一致 {path}")


def kernel_args(base, overrides):
    meta = base["meta"]
    args = []
    for key, value in ({"warmup_mode": "legacy"} | meta["params"] | overrides).items():
        args.extend(["--" + key.replace("_", "-"), str(value)])
    return [*args, "--cache", meta["cache"], "--industry-etf-cache", meta["industry_etf_cache"]]


class CandidateStudy:
    """Each qualifying close gets its own hypothetical lot and the ordinary T+1 execution path."""

    def __init__(self, name):
        self.name = name
        self.rows = []
        self.pending = []
        self.by_day = defaultdict(list)
        self.reuses_entries = name != "base"
        self.missing_at_entry = []
        if self.reuses_entries:
            first = read(OUT / "lots/base.json")
            if first["base_sha256"] != hashlib.sha256(BASE.read_bytes()).hexdigest():
                raise ValueError("候选与基准日期不一致，先重建 lots base")
            self.rows = first["rows"]
            self.missing_at_entry = first["missing_bounds"]
            # Buy price/eligibility at this open does not depend on the candidate's later exit.
            # The general signal table still includes unfilled first choices for account replay.
            for lot in first["closed"] + first["open"]:
                self.by_day[lot["d"]].append(dict(code=lot["c"], sector=lot["sector"], type=lot["t"],
                                                   rr=lot.get("rr"), conc_n=0, brk=None))

    def record(self, day, buy_day, code, sector, rank, *, pct, amount, mean_amount, tail,
               sector_ret5, sentiment, limit_up, breakout, bull_count, rr):
        self.rows.append(dict(day=day, buy_day=buy_day, code=code, rank=list(map(float, rank)),
                              pct=float(pct), amount=float(amount), mean_amount=float(mean_amount),
                              tail=float(tail) if tail is not None and math.isfinite(tail) else None,
                              sector_ret5=float(sector_ret5), sentiment=sentiment, limit_up=limit_up))
        self.pending.append(dict(code=code, sector=sector, type="B", brk=float(breakout),
                                 conc_n=bull_count, rr=round(float(rr), 3) if math.isfinite(rr) else None))

    def opening_orders(self, day):
        if self.reuses_entries:
            return self.by_day.pop(day, ())
        orders, self.pending = self.pending, []
        return orders

    def finish(self, trades, open_positions, missing, industry_meta):
        base = read(BASE)
        if industry_meta["sha256"] != base["meta"]["industry_etf"]["sha256"]:
            raise ValueError("行业 ETF 指纹变化")
        closed = [dict(c=t["code"], d=t["entry"], x=t["exit"], entry_px=t["entry_px"],
                       exit_px=t["exit_px"], exit_signal_date=t["exit_signal_date"],
                       exit_rules=t["exit_rules"], why=t["why"], exit_time=t["exit_time"],
                       t=t["type"], sector=t["sector"], weight=t["weight"], rr=t["rr"],
                       ret=round(t["ret"]*100, 3)) for t in trades]
        # Persist only independent lots. There is no account return until replay() enforces one position.
        path = OUT / "lots" / f"{self.name}.json"
        tape = {
            "exit": self.name, "rows": self.rows, "closed": closed, "open": open_positions,
            "missing_bounds": sorted(set(map(tuple, self.missing_at_entry)) | missing),
            "industry_etf": industry_meta["sha256"],
            "base_sha256": hashlib.sha256(BASE.read_bytes()).hexdigest(),
        }
        if path.is_file():
            old = read(path)
            for field in ("exit", "rows", "industry_etf", "base_sha256"):
                if old[field] != tape[field]:
                    raise ValueError(f"冻结候选档 {self.name} 的 {field} 变化")
            if set(map(tuple, old["missing_bounds"])) != set(tape["missing_bounds"]):
                raise ValueError(f"冻结候选档 {self.name} 缺失官方上下限的记录变化")
            period = EXIT[self.name].get("exit_ma", base["meta"]["params"]["exit_ma"])
            for field in ("closed", "open"):
                compare_lots(self.name, old[field], tape[field], period)
        else:
            save_frozen(path, tape)


def make_lots(name):
    from research.rebuild import topdown_v9
    base = read(BASE)
    params = base["meta"]["params"]
    required = dict(types="B", max_pos=1, min_rr=0, second_entry_days=0, pct_b_mode="abs",
                    exit_ma=7, disable_sell_rules="",
                    breakout_mode="ma7", rank="insec", min_amt_mode="fixed", exit_at_next_open=1,
                    intraday_stop=0, exit_false_break=0, tail30_local=1, market_gate="entry-off")
    if any(params.get(k) != v for k, v in required.items()) or os.environ.get("ENTRY_MODE", "open") != "open":
        raise ValueError("只支持已登记的次日开盘单仓突破策略")
    sys.argv = [str(KERNEL), *kernel_args(base, BROAD | EXIT[name])]
    topdown_v9.main(candidate_study=CandidateStudy(name))


def day_orders(rows, params):
    from engine.v7_universe import entry_blocks
    best = {}
    for r in rows:
        if not (r["pct"] > params["pct_b"] and r["amount"] > params["vol_b"] * r["mean_amount"]
                and r["amount"] >= params["min_amt"] and r["sector_ret5"] >= params["min_sec_ret5"]):
            continue
        if params["tail30_max"] >= 0 and (r["tail"] is None or not math.isfinite(r["tail"])
                                           or r["tail"] > params["tail30_max"]):
            continue
        if any(entry_blocks(r["sentiment"], r["limit_up"], sent_min=params["sent_min"],
                            min_limit_up=params["min_limit_up"])):
            continue
        old = best.get(r["buy_day"])
        if old is None or r["rank"] > old["rank"]:
            best[r["buy_day"]] = r
    return [(d, best[d]["code"]) for d in sorted(best)]


def replay(orders, outcomes):
    closed, opened = [], []
    available = ""
    for day, code in orders:
        if day < available:
            continue
        lot = outcomes.get((day, code))
        if lot is None:  # First choice failed the open. The runner does not try the second choice.
            continue
        if "x" not in lot:
            opened.append(lot)
            break
        if not day <= lot["exit_signal_date"] < lot["x"]:
            raise ValueError(f"异常 T+1 批次 {lot}")
        closed.append(lot)
        available = lot["x"]  # Selling the old lot releases cash at that very same open.
    return closed, opened


def load_study():
    base = read(BASE)
    outcomes = {}
    rows = None
    for name in EXIT:
        tape = read(OUT / "lots" / f"{name}.json")
        if tape["base_sha256"] != hashlib.sha256(BASE.read_bytes()).hexdigest():
            raise ValueError(f"基准不一致 {name}")
        if tape["missing_bounds"]:
            raise ValueError(f"{name} 缺少官方价格边界，请先核对 {tape['missing_bounds']}")
        if rows is not None and rows != tape["rows"]:
            raise ValueError(f"卖点改变了买入候选 {name}")
        rows = tape["rows"]
        lots = tape["closed"] + tape["open"]
        by_key = {(t["d"], t["c"]): t for t in lots}
        if len(by_key) != len(lots):
            raise ValueError(f"重复买入批次 {name}")
        outcomes[name] = by_key
    orders = {(e, r): day_orders(rows, base["meta"]["params"] | ENTRY[e] | REGIME[r])
              for e, r in itertools.product(ENTRY, REGIME)}
    return base, orders, outcomes


def periods(nav, trades, cost, periods):
    days = np.array(nav["days"])
    curve = np.array(nav["net_nav"])
    result = {}
    for key, (start, end) in periods.items():
        idx = np.where((days >= start) & (days <= end))[0]
        prev = curve[idx[0]-1] if idx[0] else 1.0
        path = np.r_[prev, curve[idx]]
        closed = [t for t in trades if start <= t["x"] <= end]
        wins = sum(t["exit_px"] / t["entry_px"] * (1-cost/100) > 1 for t in closed)
        result[key] = dict(net=round(100*(path[-1]/prev-1), 4), n=len(closed), wins=wins,
                           win=round(100*wins/len(closed), 4) if closed else None,
                           dd=round(100*np.max(1-path/np.maximum.accumulate(path)), 4))
    return result


def overrides(key):
    result = {}
    for group, name in zip(GROUPS, key, strict=True):
        result.update(group[name])
    return result


def name_of(key):
    return ".".join(key)


def compare_lots(key, recorded, replayed, period):
    """Allow only the MA label omitted by the old exit audit; all other fields retain exact equality."""
    if len(recorded) != len(replayed):
        raise ValueError(f"{key} 持仓笔数不一致")
    changed = 0
    label = f"stock_break_ma{period}"
    for old, new in zip(recorded, replayed, strict=True):
        if old == new:
            continue
        left, right = old.get("exit_rules", []), new.get("exit_rules", [])
        if period != 7 and (label in left) != (label in right):
            def legacy(lot):
                if label not in lot["exit_rules"]:
                    return lot
                rules = [r for r in lot["exit_rules"] if r != label]
                return dict(lot, exit_rules=rules or ["research_exit"])
            if legacy(old) == legacy(new):
                changed += 1
                continue
        raise ValueError(f"与单账户逐笔不一致 {key} {old.get('c')} {old.get('d')}")
    return changed


def compare_direct(key, official, reconstructed):
    period = official["meta"]["params"]["exit_ma"]
    closed, opened = reconstructed
    return (compare_lots(key, official["trades"], closed, period)
            + compare_lots(key, official["open_positions"], opened, period))


def select(scores, objectives, min_trades):
    choices = [k for k, s in scores.items() if s["n"] >= min_trades]
    # Stable tie break: the other objective, lower drawdown, fewer parameter overrides, then name.
    return min(choices, key=lambda k: (*(-scores[k][v] for v in objectives), scores[k]["dd"],
                                       len(overrides(k.split("."))), k))


def training_choice(scores, minimum):
    winners = {obj: select(scores, (obj, other), minimum) for obj, other in (("net","win"),("win","net"))}
    winners["steady"] = select(scores, ("worst_year_edge", "net", "win"), minimum)
    return winners


def canonical(key):
    e, r, x = key
    if key == CONTROL:
        return BASE
    for slug, folder in ((e, "entry"), (r, "regime"), (x, "exit")):
        if slug != "base" and sum(n != "base" for n in key) == 1:
            return OUT / folder / f"{slug}.json"
    return OUT / "official" / f"{name_of(key)}.json"


def evaluate(training):
    base, orders, outcomes = load_study()
    mkt_path = Path(base["meta"]["cache"])
    with mkt_path.open("rb") as f:
        market = pickle.load(f)
    codes = {c for table in outcomes.values() for _, c in table}
    marks = {d: {c: {"close": q["close"]} for c, q in quotes.items() if c in codes and "close" in q}
             for d, quotes in market.items()}
    del market
    cost = report_roundtrip_pct(base)
    start, end = base["meta"]["start"], base["meta"]["end"]
    windows = {"train": (start, TRAIN_END)} if training else {
        "full": (start, end), "2025": ("20250101", "20251231"), "2026": ("20260101", end),
        "later": ("20250101", end), "train": (start, TRAIN_END)}
    results, verified = {}, []
    for key in itertools.product(*GROUPS):
        e, r, x = key
        closed, opened = replay(orders[e, r], outcomes[x])
        direct = canonical(key)
        if direct.exists():
            compare_direct(key, read(direct), (closed, opened))
            verified.append(name_of(key))
        nav = build_nav(closed, marks, open_positions=opened, cost_pct=cost, start=start, end=end,
                        curve_decimals=None)
        stats = periods(nav, closed, cost, windows)
        if key == CONTROL:
            base_years = nav["net_by_year_pct"]
        stats["train"]["worst_year_edge"] = round(min(
            nav["net_by_year_pct"][y] - base_years[y] for y in ("2022", "2023", "2024")), 2)
        if training:
            results[name_of(key)] = stats["train"]
        else:
            results[name_of(key)] = dict(**stats, open_end=len(opened),
                                          yearly=nav["net_by_year_pct"], drop_best=nav["closed_net_drop_best_pct"])
    if training:
        minimum = math.ceil(results[name_of(CONTROL)]["n"] * 2 / 3)
        winners = training_choice(results, minimum)
        frozen = dict(through=TRAIN_END, minimum_closed=minimum, winners=winners, scores=results)
        training_path = OUT / "training.json"
        if training_path.exists():
            if read(training_path) != frozen:
                raise ValueError("已冻结的训练结果发生变化，请在新的研究版本中重跑")
        else:
            save_frozen(training_path, frozen)
        print(winners)
    else:
        frozen = read(OUT / "training.json")
        if {k: v["train"] for k, v in results.items()} != frozen["scores"]:
            raise ValueError("冻结训练记录与回放不一致")
        minimum = math.ceil(results[name_of(CONTROL)]["train"]["n"] * 2 / 3)
        if minimum != frozen["minimum_closed"] or training_choice(frozen["scores"], minimum) != frozen["winners"]:
            raise ValueError("冻结的训练排名与预先指定规则不一致")
        missing_direct = set(frozen["winners"].values()) - set(verified)
        if missing_direct:
            raise ValueError(f"先用 direct 对冻结优胜组合逐笔核验 {sorted(missing_direct)}")
        qualified = {}
        baseline = results[name_of(CONTROL)]
        for obj, name in frozen["winners"].items():
            s = results[name]
            metric = "win" if obj == "win" else "net"
            qualified[obj] = bool(all(s[y][metric] > baseline[y][metric] for y in ("2025", "2026"))
                                  and all(s["later"][metric] >= baseline["later"][metric] for metric in ("net","win"))
                                  and s["full"]["dd"] <= baseline["full"]["dd"])
        payload = dict(winners=frozen["winners"], qualified=qualified, verified=verified,
                       cost=cost, results=results)
        path = OUT / "results.json"
        if path.exists():
            # Additional direct checks must not alter the source file of the already frozen nested test.
            previous = read(path)
            if any(previous[k] != v for k, v in payload.items() if k != "verified"):
                raise ValueError("冻结的验证结果变化，请在新的研究版本中重跑")
            log = OUT / "direct_checks.json"
            update = dict(verified=verified)
            if log.exists() and read(log) != update:
                digest = hashlib.sha256("\n".join(verified).encode()).hexdigest()[:16]
                log = OUT / f"direct_checks_{digest}.json"
            save_frozen(log, update)
        else:
            save_frozen(path, payload)
        print(f"{len(results)} strategies, {len(verified)} independent matches; {qualified}")


def direct_run(key):
    base = read(BASE)
    archive = OUT / "official"
    archive.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archive) as tmp:
        signals = Path(tmp) / "signals.json"
        ledger = Path(tmp) / "trades.json"
        params = overrides(key) | {"dump_cands": str(signals)}
        subprocess.run([sys.executable, "-X", "utf8", str(KERNEL), *kernel_args(base, params),
                        "--observe-last-close", "--out", str(ledger)], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
        product = read(ledger)
        end = base["meta"]["end"]
        end_codes = [code for date, code in read(signals) if date == end]
        product["meta"]["params"]["dump_cands"] = "terminal observation"
        target = canonical(key)
        if target.exists():
            compare_direct(key, read(target), (product["trades"], product["open_positions"]))
        else:
            save_frozen(target, product)
        save_frozen(archive / f"{name_of(key)}.boundary.json", dict(date=end, code=end_codes[-1] if end_codes else None))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("lots").add_argument("exit", choices=EXIT, nargs="+")
    sub.add_parser("train")
    sub.add_parser("evaluate")
    direct = sub.add_parser("direct")
    for label, choices in zip(("entry", "regime", "exit"), GROUPS):
        direct.add_argument(label, choices=choices)
    args = parser.parse_args()
    if args.command == "lots":
        for name in args.exit:
            subprocess.run([sys.executable, "-X", "utf8", "-c",
                            "import sys; from research.rebuild.v7_frontier import make_lots; make_lots(sys.argv[1])",
                            name], cwd=ROOT, check=True)
    elif args.command == "direct":
        direct_run((args.entry, args.regime, args.exit))
    else:
        evaluate(args.command == "train")


if __name__ == "__main__":
    main()
