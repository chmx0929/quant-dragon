"""联合测试：在买点排名之后、开盘成交之前连接买点和独立卖出路径。"""
import argparse
import csv
import gzip
import hashlib
import json
import math
import pickle
from collections import defaultdict
from pathlib import Path

import numpy as np

from config.fees import report_roundtrip_pct
from config.v7 import LOOKBACK_TDAYS
from research.rebuild import v7_frontier as study
from research.rebuild import v7_frontier_diagnostics as diagnostics
from scripts.v7_nav import build_nav

ROOT = Path(__file__).resolve().parents[2]
DESIGN = json.loads((ROOT / "research/frontier/ma_selection_20261207.json").read_bytes())
CUTOFF = [DESIGN[k] for k in ("train_end", "validation_end", "test_end")]
FIELDS = ("train", "2025", "2026", "full")
OUT = ROOT / "reports/v7_ma_joint"


def encode_orders(schedules, days):
    """多个等价的参数保留标签，但每天只为每个不同的指令序列计算一次账户。"""
    aliases = defaultdict(list)
    for name, orders in schedules.items():
        ordered = tuple(tuple(order) for order in orders)
        if [d for d, _ in ordered] != sorted({d for d, _ in ordered}):
            raise ValueError(f"每日只允许一个、且按日期升序的首选 {name}")
        aliases[ordered].append(name)
    keys = {key for orders in aliases for key in orders}
    ids = {key: i for i, key in enumerate(sorted(keys), 1)}
    day_index = {d: i for i, d in enumerate(days)}
    matrix = np.zeros((len(aliases), len(days)), dtype=np.int32)
    for i, orders in enumerate(aliases):
        for key in orders:
            matrix[i, day_index[key[0]]] = ids[key]
    return ids, matrix, list(aliases.values())


def endpoint_terms(ids, lots, days, marks, fee):
    # 0 用作无订单/未成交的哨兵。数据缺价的持仓沿用此前最近有效收盘。
    last = len(days)
    day_index = {d: i for i, d in enumerate(days)}
    departures = np.full(len(ids) + 1, -1, dtype=np.int32)
    terms = np.zeros((len(ids) + 1, 9))
    factor = 1 - fee / 100
    for key, batch in lots.items():
        if key not in ids:
            continue
        i = ids[key]
        entry, code = key
        price = batch["entry_px"]
        exit_date = batch.get("x", "99999999")
        if exit_date != "99999999" and not entry <= batch["exit_signal_date"] < exit_date:
            raise ValueError(f"卖出日期与 T+1 冲突 {key}")
        departures[i] = day_index[exit_date] if exit_date in day_index else last
        for j, end in enumerate(CUTOFF):
            if entry > end:
                continue
            if exit_date <= end:
                net = batch["exit_px"] / price * factor
                terms[i, j*3:j*3+3] = [math.log(net), 1, net > 1]
            else:
                mark = price
                for d in reversed(days[day_index[entry]:day_index[end] + 1]):
                    close = (marks[d].get(code) or {}).get("close")
                    if close and math.isfinite(close) and close > 0:
                        mark = close
                        break
                terms[i, j*3] = math.log(mark / price * math.sqrt(factor))
    return departures, terms


def account_scores(matrix, departures, terms):
    """release 是真实退出日，允许同一开盘卖旧买新；未平批次占仓至区间终点。"""
    total = np.zeros((len(matrix), 9))
    release = np.zeros(len(matrix), dtype=np.int32)
    for day, orders in enumerate(matrix.T):
        take = (release <= day) & (departures[orders] >= 0)
        if take.any():
            lots = orders[take]
            release[take] = departures[lots]
            total[take] += terms[lots]
    cumulative = total.reshape(-1, 3, 3)
    return np.concatenate((cumulative[:, :1], np.diff(cumulative, axis=1), cumulative[:, -1:]), axis=1)


def profile(row):
    return {p: {"net": round(100*math.expm1(s[0]), 5), "n": int(s[1]), "wins": int(s[2]),
                "win": round(100*s[2]/s[1], 5) if s[1] else None}
            for p, s in zip(FIELDS, row, strict=True)}


def eligible(s, b):
    return (s["n"] >= math.ceil(b["n"] * 2 / 3) and s["win"] is not None
            and s["net"] >= b["net"] and s["win"] >= b["win"])


def selection_key(row, baseline, days):
    periods = ("train", "2025")
    if not all(eligible(row[p], baseline[p]) for p in periods):
        return None
    gains = [244/days[p] * math.log((100+row[p]["net"])/(100+baseline[p]["net"])) for p in periods]
    return (-min(gains), -min(row[p]["win"]-baseline[p]["win"] for p in periods), row["buy"], row["sell"])


def detail(orders, lots, market, fee, baseline, windows):
    closed, opened = study.replay(orders, lots)
    nav = build_nav(closed, market, open_positions=opened, cost_pct=fee, start=windows["full"][0],
                    end=windows["full"][1], curve_decimals=None)
    report = dict(meta=baseline["meta"], trades=closed, open_positions=opened)
    dates, values, stress = diagnostics.day_stats(report, market, fee, windows["2026"])
    _, control, _ = diagnostics.day_stats(baseline, market, fee, windows["2026"])
    # 日常选股的信号日需要 252 根日线；把首次建仓顺延一个开盘，模拟空仓启动。
    first_open = nav["days"][LOOKBACK_TDAYS + 2]
    warm_closed, warm_open = study.replay([(d, c) for d, c in orders if d >= first_open], lots)
    warm = build_nav(warm_closed, market, open_positions=warm_open, cost_pct=fee, start=first_open,
                     end=windows["full"][1])
    return dict(periods=study.periods(nav, closed, fee, windows), stress=stress,
                full_warmup=dict(first_open=first_open, n=len(warm_closed), net=warm["net_cum_pct"],
                                 win=warm["closed_net_win_pct"], dd=warm["mdd_net_nav_pct"]),
                drop_best=nav["closed_net_drop_best_pct"], open_end=len(opened),
                paired_2026=diagnostics.compare(control, values, diagnostics.sampled_days(len(dates))),
                trades=closed, open_positions=opened)


def lot_table(path):
    batch = json.loads(path.read_bytes())
    records = batch["closed"] + batch["open"]
    table = {(lot["d"], lot["c"]): lot for lot in records}
    if len(table) != len(records):
        raise ValueError(f"重复入场批次 {path}")
    return table


def run(args):
    registration = ROOT / "research/frontier/ma_selection_20261207.json"
    report = study.read(ROOT / DESIGN["baseline_archive"])
    fee = report_roundtrip_pct(report)
    order_input = study.read(args.entry / "orders.json")
    if hashlib.sha256((args.entry / "tape.json").read_bytes()).hexdigest() != order_input["tape_sha256"]:
        raise ValueError("买点首选指令与候选批次版本不一致")
    schedules = order_input["orders"]
    reference = lot_table(args.entry / "tape.json")
    base_buy = "base__any__any"
    study.compare_direct("train_net", report, study.replay(schedules[base_buy], reference))
    with args.market.open("rb") as fp:
        market_sha = hashlib.file_digest(fp, "sha256").hexdigest()
        sell_study = study.read(args.exit / "results.json")
        if (market_sha != sell_study["market_sha256"]
                or order_input["tape_sha256"] != sell_study["source_tape_sha256"]):
            raise ValueError("联合测试的股票行情或入场批次与卖点实验不一致")
        fp.seek(0)
        market = pickle.load(fp)
    codes = {c for _, c in reference}
    days = sorted(d for d in market if report["meta"]["start"] <= d <= CUTOFF[-1])
    marks = {d: {c: {"close": q["close"]} for c, q in market[d].items()
                 if c in codes and "close" in q} for d in days}
    del market
    windows = dict(train=(days[0], CUTOFF[0]), full=(days[0], days[-1]),
                   **{"2025": ("20250101", CUTOFF[1]), "2026": ("20260101", CUTOFF[2])})
    lengths = {p: sum(lo <= d <= hi for d in days) for p,(lo,hi) in windows.items()}
    ids, matrix, aliases = encode_orders(schedules, days)
    ref_terms = endpoint_terms(ids, reference, days, marks, fee)
    baseline = profile(account_scores(matrix, *ref_terms)[next(i for i,v in enumerate(aliases) if base_buy in v)])
    stats = {}
    counts = dict(total=0, full_sample=0, double_full=0, double_full_sample=0, qualify_2025=0,
                  double_both_later_years=0)
    parameters = ("buy", "sell", *[f"{p}_{k}" for p in FIELDS for k in ("net", "win", "n", "wins")])
    args.out.mkdir(parents=True, exist_ok=True)
    registered_exits = study.read(args.exit / "manifest.json")["profiles"]
    exits = [args.exit / "lots" / (name + ".json") for name in sorted(registered_exits)]
    if not exits or not all(path.is_file() for path in exits):
        raise ValueError("登记的卖点批次尚未全部完成")
    pending = args.out / "joint.tmp.gz"
    with gzip.open(pending,"wt",newline="",encoding="utf8") as fp:
        writer = csv.DictWriter(fp, fieldnames=parameters)
        writer.writeheader()
        for path in exits:
            lots = lot_table(path)
            if lots.keys() != reference.keys() or any(lot["entry_px"] != reference[k]["entry_px"] for k,lot in lots.items()):
                raise ValueError(f"买点与卖点批次或价格不一致 {path}")
            scores = account_scores(matrix, *endpoint_terms(ids, lots, days, marks, fee))
            for alias, scoreset in zip(aliases, scores, strict=True):
                record = profile(scoreset)
                full = record["full"]
                base = baseline["full"]
                both = (full["win"] or 0) > base["win"] and full["net"] > base["net"]
                sample = full["n"] >= math.ceil(2*base["n"]/3)
                # 等价指令之间以标识符排序，严格匹配事前登记的并列处理。
                row = dict(buy=min(alias), sell=path.stem, **record)
                short = selection_key(row, baseline, lengths)
                ranks = {"time_selected": short}
                ranks["unrestricted_net"] = (-full["net"], -(full["win"] or 0), row["buy"], row["sell"])
                if sample:
                    ranks["full_net"] = (-full["net"], -(full["win"] or 0), row["buy"], row["sell"])
                    ranks["full_win"] = (-(full["win"] or 0), -full["net"], row["buy"], row["sell"])
                    if both:
                        ranks["full_double"] = ranks["full_net"]
                for key, rank in ranks.items():
                    if rank is not None and (key not in stats or rank < stats[key][0]):
                        stats[key] = (rank, row)
                counts["total"] += len(alias)
                counts["full_sample"] += len(alias)*int(sample)
                counts["double_full"] += len(alias)*int(both)
                counts["double_full_sample"] += len(alias)*int(both and sample)
                counts["qualify_2025"] += len(alias)*int(short is not None)
                both_years = all(record[p]["net"] > baseline[p]["net"]
                                 and (record[p]["win"] or 0) > baseline[p]["win"] for p in ("2025", "2026"))
                counts["double_both_later_years"] += len(alias)*int(both and sample and both_years)
                flat = {f"{p}_{k}":v for p in FIELDS for k,v in record[p].items()}
                for name in alias:
                    writer.writerow(dict(buy=name, sell=path.stem, **flat))
    pending.replace(args.out / "joint.csv.gz")
    selected = {key: value[1] for key,value in stats.items()}
    details = {}
    for key, item in selected.items():
        table = lot_table(args.exit / "lots" / (item["sell"] + ".json"))
        result = detail(schedules[item["buy"]], table, marks, fee, report, windows)
        for p in FIELDS:
            for metric in ("net", "win", "n"):
                actual, expected = result["periods"][p][metric], item[p][metric]
                if actual == expected:
                    continue
                if actual is None or expected is None or not math.isclose(actual, expected, abs_tol=0.00011):
                    raise ValueError(f"净值或胜率无法独立对账 {key}/{p}/{metric}")
        path = args.out / (key + ".json")
        study.save(path, result)
        details[key] = {k: v for k,v in result.items() if k not in ("trades", "open_positions")}
    info = dict(baseline=baseline, counts=counts, selected=selected, details=details, market_sha256=market_sha,
                market=str(args.market), tape_sha256=order_input["tape_sha256"],
                number_buy=len(schedules), distinct_buy_orders=len(aliases), number_sell=len(exits),
                sha256_registration=hashlib.sha256(registration.read_bytes()).hexdigest())
    base_diagnostics = detail(schedules[base_buy], reference, marks, fee, report, windows)
    info["baseline_details"] = {k: v for k,v in base_diagnostics.items() if k not in ("trades", "open_positions")}
    study.save(args.out / "summary.json", info)
    print(json.dumps({"counts": counts, "winners":selected}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entry", type=Path, default=ROOT / "reports/v7_alignment/entry")
    parser.add_argument("--exit", type=Path, default=ROOT / "reports/v7_alignment/exit")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--market", type=Path, default=ROOT / "data/backtest/cache/marketx_20220104_20261204.pkl")
    run(parser.parse_args())
