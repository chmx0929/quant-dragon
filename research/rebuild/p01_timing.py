"""P01 时点复核。比较截断前缀、开盘换仓假设，探索分支隔离存放。"""
from __future__ import annotations

import argparse
import os
import math
import pickle
import json
from pathlib import Path
import shlex
import subprocess
import sys

from config import v7

ROOT = Path(__file__).resolve().parents[2]
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
END = "20261204"
CUT = "20241231"
AUDIT = ROOT / "reports/credibility_20261212"
LAB = ROOT / "artifacts/further_20261212/p01"
CASES = ("standard", "prefix", "rotation", "no_limit", "no_limit_rotation")


def replay(name):
    end = CUT if name == "prefix" else END
    if not v7.research_allowed(end, "tuning")[0] or os.environ.get("ENTRY_MODE", "open") != "open":
        raise ValueError("仅限允许研究的区间及次日开盘成交")
    out = LAB if name.startswith("no_limit") else AUDIT
    out.mkdir(exist_ok=True, parents=True)
    cmd = shlex.split(v7.as_command(CACHE, "OUTPUT", end))
    cmd[0] = sys.executable
    cmd[cmd.index("OUTPUT")] = str(out / f"{name}.json")
    if name.endswith("rotation"):
        cmd[cmd.index("--avoid-open-rotation") + 1] = "0"
    if name.startswith("no_limit"):
        # 在已知信号日涨幅上截断，排除接近涨停的突破。无次日信息。
        cmd[cmd.index("--pct-max") + 1] = "9.5"
    cmd += ["--dump-cands", str(out / f"{name}_candidates.json"), "--observe-last-close"]
    print(f"replaying {name}", flush=True)
    with (out / f"{name}.log").open("w", encoding="utf8") as log:
        subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})


def read(path):
    return json.loads(path.read_bytes())


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")


def load(path):
    with path.open("rb") as fh:
        return pickle.load(fh)


def verify_prefix(full, short, all_candidates, short_candidates, end=CUT):
    """对比所有入围和首选（末日也纳入）、已平仓记录、跨截点持仓及已触发卖单。"""
    candidates = [pair for pair in all_candidates if pair[0] <= end]
    if candidates != short_candidates:
        raise ValueError("截断后的候选或首选变化")
    if [t for t in full["trades"] if t["x"] <= end] != short["trades"]:
        raise ValueError("截断后的平仓记录变化")

    def at_cut(t):
        exit_signal = t.get("exit_signal_date")
        return (t["d"], t["c"], t["entry_px"], t["sector"],
                exit_signal if exit_signal and exit_signal <= end else None)

    held = [at_cut(t) for t in full["trades"] + full["open_positions"]
            if t["d"] <= end < t.get("x", "99999999")]
    if held != [at_cut(t) for t in short["open_positions"]]:
        raise ValueError("截断日的持仓或待卖状态变化")
    unique = len(set(map(tuple, candidates)))
    return dict(end=end, candidate_records=len(candidates), distinct_candidates=unique,
                first_choices=len(candidates) - unique, closed=len(short["trades"]), open=len(held))


def cash_book(report, days, raw, adjusted, extra_slip=0.0, initial=40_000):
    """单仓、禁止同开盘换仓。按信号收盘原价和放弃线预留资金，不用明早开盘价反推手数。"""
    from config.fees import buy_cash, sell_cash
    from engine.v7_execution import high_open_cutoff

    trades = report["trades"] + report["open_positions"]
    entry = {t["d"]: t for t in trades}
    if len(entry) != len(trades):
        raise ValueError("同日多仓")
    holding = None
    cash = peak = float(initial)
    worst = 0.0
    book, equity = [], {}
    changed = 0
    for i, day in enumerate(days):
        if day in entry:
            if holding is not None or not i:
                raise ValueError("没有空仓或缺少信号日")
            t = entry[day]
            code = t["c"]
            signal = days[i - 1]
            cap = float(high_open_cutoff(raw[signal][code]["close"], v7.as_backtest_args()["abort_open_gap"])) - .01
            price = raw[day][code]["open"]
            if price > cap + 1e-8 or cap <= 0:
                raise ValueError(f"{code} {day} 开盘超出预留上限，需重做委托模拟")
            shares = int(cash / cap / 100) * 100
            while shares > 0 and buy_cash(cap * shares, code) + extra_slip * cap * shares > cash:
                shares -= 100
            if not shares:
                raise ValueError("资金不足一手，需从委托阶段重跑")
            cost = buy_cash(price * shares, code) + extra_slip * price * shares
            before = cash
            cash -= cost
            holding = t
            mark = t["entry_px"]
            book.append(dict(signal=signal, buy=day, code=code, budget_cap=cap, shares=shares,
                             open=price, spent=cost, cash=cash))
        if holding is not None and day == holding.get("x"):
            # 跨分红则按复权比值等价估值，并记录次数，避免把复权价作为真实报价下单。
            equivalent = price * shares * holding["exit_px"] / holding["entry_px"]
            raw_exit = raw[day][code]["open"]
            changed += int(abs(equivalent / shares - raw_exit) > .005)
            cash += sell_cash(equivalent, code) - extra_slip * equivalent
            book[-1].update(sell=day, exit_open=raw_exit, net_pct=100 * (cash / before - 1), balance=cash)
            holding = None
        value = cash
        if holding is not None:
            mark = (adjusted[day].get(code) or {}).get("close") or mark
            value += shares * price * mark / holding["entry_px"]
        equity[day] = value
        peak = max(peak, value)
        worst = max(worst, 1 - value / peak)
    closed = [r["net_pct"] for r in book if "net_pct" in r]
    return dict(initial=initial, end_value=value, net_pct=100 * (value / initial - 1), dd_pct=100 * worst,
                trades=len(closed), win_pct=100 * sum(x > 0 for x in closed) / len(closed) if closed else None,
                extra_slip=extra_slip, adjusted_exits=changed, open=int(holding is not None),
                book=book, equity=equity)


def participation(book, auctions, scale):
    """09:30 代理量仅用于事后诊断，绝不参与信号、报价、股数与收益。"""
    values = []
    missing = 0
    for row in book:
        code = row["code"]
        for side, key in (("buy", "open"), ("sell", "exit_open")):
            day = row.get(side)
            if not day:
                continue
            auction = auctions.get(day, {}).get(code) or {}
            px, vol = auction.get("o"), auction.get("vol")
            if (not all(x and math.isfinite(x) and x > 0 for x in (px, vol))
                    or abs(px - row[key]) > .0051):
                missing += 1
                continue
            ratio = row["shares"] * scale(code, day) / scale(code, row["buy"]) / vol
            row[side + "_volume_pct"] = round(ratio * 100, 5)
            values.append(ratio)
    return dict(comparable=len(values), missing=missing, above_10pct=sum(v > .1 for v in values),
                above_100pct=sum(v > 1 for v in values), max_pct=100 * max(values, default=0))


def data_checks(market, days):
    from engine.v7_universe import daily_scores, load_master
    from scripts.sentiment_daily import compute

    series = daily_scores(ROOT / "data/sentiment/series.pkl")
    limits = load(ROOT / "data/limit/limit_list.pkl")
    broken = load(ROOT / "data/limit/limit_list_z.pkl")
    for d in days:
        score = compute(d, market, limits, broken)
        if score["warn"] or score["score"] != series.get(d):
            raise ValueError(f"{d} 情绪数据不完整或与重算不一致")
    master = load_master(days[-1])
    retired = {c for c, (board, _, end) in master["stocks"].items()
               if board == "主板" and days[0] < end <= days[-1]}
    absent = set(retired)
    for d in days:
        absent.difference_update(market[d])
    return master, dict(sessions=len(days), matched_scores=len(days), retired=len(retired),
                        retired_no_quotes=sorted(absent))


def audit(include_trial=False):
    if not v7.research_allowed(END, "tuning")[0]:
        raise ValueError("封存数据禁止选参")
    from config.fees import SLIPPAGE, report_roundtrip_pct
    from engine.v7_execution import PriceScale
    from engine.v7_universe import eligible
    from research.rebuild.p01_optimization import evaluate, paired_quarters
    from scripts.v7_nav import build_nav
    from scripts.v7_review import check_replay

    full, short, rotation = [read(AUDIT / f"{k}.json") for k in CASES[:3]]
    out = {"prefix": verify_prefix(full, short, read(AUDIT / "standard_candidates.json"),
                                   read(AUDIT / "prefix_candidates.json"))}
    check_replay(full, ROOT / CACHE, END)
    check_replay(short, ROOT / CACHE, CUT)
    market = load(ROOT / CACHE)
    days = sorted(market)
    if (days[0], days[-1]) != (v7.HISTORY_START, END):
        raise ValueError("行情区间不一致")
    master, out["data"] = data_checks(market, days)
    raw = load(ROOT / CACHE.replace("marketx_", "marketx_raw_"))
    scale = PriceScale(CACHE, ROOT / "data/adj/adj_factor.pkl")
    auctions = load(ROOT / "data/auction/auction_o.pkl")
    fee = report_roundtrip_pct(full)
    short_nav = build_nav(short["trades"], market, open_positions=short["open_positions"],
                          start=days[0], end=CUT, cost_pct=fee, curve_decimals=None)
    previous = ROOT / "reports/audit_20261212/observed.json"
    if previous.exists():
        old = read(previous)
        out["matches_old_observed"] = all(rotation[k] == old[k] for k in ("trades", "open_positions"))
    reports = {"standard": full, "rotation": rotation}
    comparisons, controls = {}, {}
    if include_trial:
        for name in CASES[3:]:
            reports[name] = read(LAB / f"{name}.json")
    for name, report in reports.items():
        meta = report["meta"]
        expected = dict(full["meta"]["params"], dump_cands=meta["params"]["dump_cands"])
        if name.endswith("rotation"):
            expected["avoid_open_rotation"] = 0
        if name.startswith("no_limit"):
            expected["pct_max"] = 9.5
        if (meta["params"] != expected or report_roundtrip_pct(report) != fee or
                meta["price_bounds"]["missing"] or meta["index_missing"]["n"] or
                meta["tail30_missing_candidates"] or report["mv_filter"]["days_without_panel"]):
            raise ValueError(f"{name} 参数或行情缺失")
        summary, nav = evaluate(report, market, fee)
        if name == "standard":
            if nav["net_nav"][:len(short_nav["days"])] != short_nav["net_nav"]:
                raise ValueError("截断后的日净值变化")
            out["prefix"]["nav_days"] = len(short_nav["days"])
        summary["double_slip"] = evaluate(report, market, fee + 200 * SLIPPAGE)[0]["periods"]["full"]
        all_lots = report["trades"] + report["open_positions"]
        count = 0
        for t in all_lots:
            code, buy = t["c"], t["d"]
            if not all(eligible(master, code, d) for d in (days[days.index(buy) - 1], buy)):
                raise ValueError("买入资格不合规")
            if "x" in t and not (buy <= t["exit_signal_date"] < t["x"] and t["exit_time"] == "09:30"):
                raise ValueError("交易日期或时点不合规")
            for d, px in ((buy, t["entry_px"]), (t.get("x"), t.get("exit_px"))):
                if d is None:
                    continue
                actual = raw[d][code]["open"]
                if abs(px / scale(code, d) * scale(code, END) - actual) > .005:
                    raise ValueError(f"{code} {d} 复权还原开盘价与原价不符")
                count += 1
        summary["prices_verified"] = count
        summary["rotations"] = len({t["d"] for t in all_lots} & {t["x"] for t in report["trades"]})
        target = LAB if name.startswith("no_limit") else AUDIT
        if not name.endswith("rotation"):
            for key, slip in (("cash", 0.), ("cash_double_slip", SLIPPAGE)):
                result = cash_book(report, days, raw, market, slip)
                result["participation"] = participation(result["book"], auctions, scale)
                dump(target / f"{name}_{key}.json", result)
                summary[key] = {k: v for k, v in result.items() if k not in ("book", "equity")}
        if name.startswith("no_limit"):
            baseline = "rotation" if name.endswith("rotation") else "standard"
            summary["paired_quarters"] = paired_quarters(controls[baseline], nav)
            comparisons[name] = summary
        else:
            controls[name] = nav
            out[name] = summary
        print(name, summary["periods"]["full"], summary.get("cash"))
    if include_trial:
        dump(LAB / "comparison.json", {k: out[k] for k in controls} | comparisons)
    dump(AUDIT / "summary.json", out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("case", nargs="+", choices=(*CASES, "audit", "compare"))
    for case in ap.parse_args().case:
        if case in ("audit", "compare"):
            audit(include_trial=case == "compare")
        else:
            replay(case)
