"""P01 预注册实验 2。仅核验信号日收盘位置，保持单仓撮合与已观测成分口径。"""
from __future__ import annotations

import argparse
import math
import os
import pickle

import numpy as np

from config import v7
from config.fees import SLIPPAGE, report_roundtrip_pct
from research.rebuild import v7_frontier as study
from research.rebuild import v7_ma_exit as frozen
from research.rebuild.topdown_v9 import upper_quartile_close
from research.rebuild.verify_factorial_direct import run
from scripts.v7_nav import build_nav

OUT = study.ROOT / "reports/optimization_20261212/p01"
START, END = "20220104", "20261204"
PERIODS = frozen.PERIODS | {"late": ("20250101", END)}
CASES = {"observed": {}, "upper_quartile": {"upper_quartile_close": 1}}


def replay(name):
    if os.environ.get("ENTRY_MODE", "open") != "open":
        raise ValueError("仅支持开盘成交")
    if not v7.research_allowed(END, "tuning")[0]:
        raise ValueError("禁止使用封存数据选参")
    OUT.mkdir(parents=True, exist_ok=True)
    run(
        v7.FACTORIAL_BUY_PROFILE, v7.FACTORIAL_SELL_PROFILE, OUT / f"{name}.json",
        sector_source="fine-pit", warmup_mode="live", risk_index=v7.FACTORIAL_RISK_INDEX,
        prehistory_dir=study.ROOT / "data/backtest/v7_prehistory_20220104",
        concept_members="observed", fine_proxies="observed", entry_overrides=CASES[name],
    )


def check_pair(reports):
    """缺少历史成分、日线预热、成交边界或参数不匹配时，不能沿用此对照。"""
    base = reports["observed"]
    original = base["meta"]["params"]
    required = dict(sector_source="fine-pit", fine_proxies="observed", concept_members="observed",
                    warmup_mode="live", max_pos=1, exit_at_next_open=1, min_list_days=v7.MIN_LIST_DAYS)
    if any(original.get(k) != v for k, v in required.items()) or original.get("upper_quartile_close"):
        raise ValueError("基准回放与约定不符")
    for name, overrides in CASES.items():
        report = reports[name]
        meta = report["meta"]
        if meta["params"] != original | overrides:
            raise ValueError(f"{name} 存在非预注册参数变化")
        if ((meta["start"], meta["end"]) != (START, END)
                or not v7.research_allowed(meta["end"], "tuning")[0]
                or meta["params_snapshot"]["sha256"] != v7.params_snapshot()["sha256"]
                or meta["prehistory"]["base_sha256"]["market"] != frozen.MARKET_SHA
                or meta["prehistory"]["market_sessions"] < 252
                or meta["price_bounds"]["missing"] or meta["index_missing"]["n"]
                or meta["tail30_missing_candidates"] or meta["exit_close_fallback"]["n"]):
            raise ValueError(f"{name} 期间、参数或行情核验失败")
        for field in ("prehistory", "alignment_study", "research_exit_profile", "concept_coverage"):
            if meta[field] != base["meta"][field]:
                raise ValueError(f"{name} 的 {field} 不一致")
        fee = report_roundtrip_pct(report)
        if fee is None or not 0 < fee < 100 or fee != report_roundtrip_pct(base):
            raise ValueError("两组费率缺失或不同")
        if any(not (START <= t["d"] <= t["exit_signal_date"] < t["x"] <= END)
               for t in report["trades"]):
            raise ValueError("成交日期不合规")
    reference = study.ROOT / "reports/audit_20261212/observed.json"
    if reference.exists():
        previous = study.read(reference)
        if any(previous[k] != base[k] for k in ("trades", "open_positions")):
            raise ValueError("基准偏离上次按日可见成分的逐笔记录，请先核对输入")
    return reference.exists()


def passed_checks(base, trial):
    """实验 2 必须同时满足所有预登记条件。分段净值跨段延续，胜率按退出日。"""
    p, q = base["periods"], trial["periods"]
    checks = {"full_n": q["full"]["n"] >= 80, "dd": q["full"]["dd"] <= p["full"]["dd"],
              "drop3": trial["drop3_exact_pct"] is not None and trial["drop3_exact_pct"] > 0}
    for split in ("train", "late"):
        x, y = p[split], q[split]
        checks[split + "_n"] = y["n"] >= 30
        checks[split + "_return"] = y["net"] > x["net"]
        checks[split + "_win"] = bool(x["n"] and y["n"] and y["wins"] * x["n"] > x["wins"] * y["n"])
    return {name: bool(ok) for name, ok in checks.items()}


def evaluate(report, market, fee):
    trades = report["trades"]
    nav = build_nav(trades, market, open_positions=report["open_positions"], start=START, end=END,
                    cost_pct=fee, curve_decimals=None)
    factors = sorted(t["exit_px"] / t["entry_px"] * (1 - fee / 100) for t in trades)
    periods = study.periods(nav, trades, fee, PERIODS)
    # study.periods 出表时保留四位小数，正式比较使用未舍入的同段净值与回撤。
    equity = np.asarray([1.0, *nav["net_nav"]])
    days = np.asarray(nav["days"])
    for name, (start, end) in PERIODS.items():
        first, last = np.searchsorted(days, start), np.searchsorted(days, end, side="right")
        path = equity[first:last + 1]
        periods[name].update(net=float(100 * (path[-1] / path[0] - 1)),
                             dd=float(100 * np.max(1 - path / np.maximum.accumulate(path))))
    summary = dict(
        periods=periods, fee_pct=fee, open_at_end=len(report["open_positions"]),
        drop_best=nav["closed_net_drop_best_pct"],
        drop3_exact_pct=100 * (math.prod(factors[:-3]) - 1) if len(factors) > 3 else None,
        mean_net_pct=100 * (sum(factors) / len(factors) - 1) if factors else None,
        median_net_pct=nav["closed_net_median_pct"], by_year=nav["net_by_year_pct"],
    )
    return summary, nav


def paired_quarters(base, trial):
    """同时重抽两组相同季度的日净值收益，描述超额对不同市场阶段的敏感性。"""
    if not base["days"] or base["days"] != trial["days"]:
        raise ValueError("对照净值交易日不一致")
    quarterly = {}
    relative = np.asarray(trial["net_nav"]) / np.asarray(base["net_nav"])
    changes = np.diff(np.log(relative), prepend=0.0)
    for d, v in zip(base["days"], changes, strict=True):
        key = d[:4] + "Q" + str((int(d[4:6]) - 1) // 3 + 1)
        quarterly[key] = quarterly.get(key, 0.0) + float(v)
    sample = np.array(list(quarterly.values()))
    rng = np.random.default_rng(20261212)
    sums = rng.choice(sample, size=(10000, len(sample))).sum(axis=1)
    return dict(quarters=len(sample), better=int((sample > 1e-12).sum()),
                worse=int((sample < -1e-12).sum()),
                relative_wealth_pct={k: 100 * math.expm1(v) for k, v in quarterly.items()},
                positive_resamples_pct=float((sums > 1e-12).mean() * 100),
                relative_wealth_p05_p50_p95_pct=(100 * np.expm1(np.quantile(sums, [.05, .5, .95]))).tolist())


def summarize():
    reports = {name: study.read(OUT / f"{name}.json") for name in CASES}
    matched = check_pair(reports)
    if frozen.digest(frozen.MARKET) != frozen.MARKET_SHA:
        raise ValueError("日线数据与冻结输入不符")
    with frozen.MARKET.open("rb") as fh:
        market = pickle.load(fh)
    days = sorted(d for d in market if START <= d <= END)
    previous = dict(zip(days[1:], days[:-1], strict=True))
    for row in reports["upper_quartile"]["trades"] + reports["upper_quartile"]["open_positions"]:
        # 引擎买入当日受阻就跳过，不挂至后日，故可逐笔反查前一交易日。
        bar = market[previous[row["d"]]][row["c"]]
        if not upper_quartile_close(bar["high"], bar["low"], bar["close"]):
            raise ValueError(f"交易未通过信号日收盘位置核验 {row}")
    results, curves, entries = {}, {}, {}
    for name, report in reports.items():
        fee = report_roundtrip_pct(report)
        results[name], curves[name] = evaluate(report, market, fee)
        # 仅提高双边滑点各 15bp，复用成交而不重排信号，属于费用压力测试。
        stress, _ = evaluate(report, market, fee + 200 * SLIPPAGE)
        results[name]["double_slippage"] = stress["periods"]["full"]
        entries[name] = {(t["d"], t["c"]) for t in report["trades"] + report["open_positions"]}
    base, trial = entries["observed"], entries["upper_quartile"]
    checks = passed_checks(results["observed"], results["upper_quartile"])
    summary = dict(
        start=START, end=END, matched_audit=matched, profile=v7.params_snapshot()["sha256"],
        cases=results, close_filter=reports["upper_quartile"]["meta"]["close_filter"],
        common_entries=len(base & trial), removed=sorted(base - trial), added=sorted(trial - base),
        quarters=paired_quarters(curves["observed"], curves["upper_quartile"]),
        checks=checks, passed=all(checks.values()),
    )
    study.save(OUT / "summary.json", summary)
    full = results["upper_quartile"]["periods"]["full"]
    print(f"P01 收盘位置试验 · {full['n']} 笔，净胜率 {full['win']}%，累计 {full['net']:.2f}%")
    print("判定", checks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=[*CASES, "summary", "all"], nargs="?", default="all")
    case = parser.parse_args().case
    for key in CASES:
        if case in ("all", key):
            replay(key)
    if case in ("all", "summary"):
        summarize()
