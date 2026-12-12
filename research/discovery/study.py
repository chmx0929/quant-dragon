"""D01 和 D02 按日期分阶段开发、筛选与最后复核。每阶段单独保存选取依据和逐笔记录。"""
import argparse
import json
import math
from pathlib import Path

from research.discovery import small
from research.discovery.dataset import END, OUT, ROOT, START, digest, load, save
from research.discovery.portfolio import Limits, replay
from research.discovery.signals import PATTERNS, shortlist

DEV_END, SELECT_END = "20241231", "20251231"
CANDIDATES = {
    "D01": [f"{key}-{h}" for key in PATTERNS for h in (1, 4)],
    "D02": [f"{key}-{h}" for key in small.PATTERNS for h in (4, 10)],
}


def metrics(result, start, end):
    """从上一收盘净值延续。年内收益计入浮动盈亏，胜率按实际卖出日。"""
    rows = [r for r in result["trades"] if start <= r["exit"] <= end]
    days = result["days"]
    first = next(i for i, d in enumerate(days) if d >= start)
    last = max(i for i, d in enumerate(days) if d <= end)
    path = result["equity"][first:last+1]
    base = result["equity"][first-1] if first else result["initial"]
    peak = base
    dd = 0.0
    for value in path:
        peak = max(peak, value)
        dd = max(dd, 1 - value / peak)
    win = sum(t["net_pct"] > 0 for t in rows) / len(rows) if rows else 0
    pnl = path[-1] / base
    score = math.log(pnl) * 244 / len(path) + win - dd
    return dict(n=len(rows), win_pct=100 * win if rows else None, net_pct=100 * (pnl - 1),
                drawdown_pct=100 * dd, days=len(path), score=score,
                mean_net_pct=sum(t["net_pct"] for t in rows) / len(rows) if rows else None)


def passes(row):
    return row["n"] >= 10 and row["net_pct"] > 0 and row["win_pct"] >= 50


def shortlist_names(development):
    eligible = [name for name in development if development[name]["n"] >= 30]
    if not eligible:
        raise RuntimeError("无候选达到开发笔数要求")
    return sorted(eligible, key=lambda x: (-development[x]["score"], x))[:3]


def choose(development, validation):
    if set(validation) != set(shortlist_names(development)):
        raise ValueError("筛选名单与开发结果不同")
    return min(validation, key=lambda name: (not passes(validation[name]),
               -(development[name]["score"] + validation[name]["score"]) / 2, name))


def scenario(panel, signals, limits, name, *, shock=False):
    pattern, horizon = name.split("-")
    return replay(panel, signals[pattern], limits, int(horizon), slip_mult=2 if shock else 1)


def run_id(family):
    """防止切换时点数据或改规则后复用上一阶段的选择。"""
    folder = Path(__file__).parent
    files = [OUT / "inputs.json", folder / "signals.py", folder / "portfolio.py",
             folder / "dataset.py", folder / "study.py", ROOT / "config/fees.py",
             ROOT / "config/v7.py", ROOT / "engine/v7_universe.py",
             ROOT / "engine/v7_limits.py", ROOT / "engine/v7_execution.py"]
    if family == "D02":
        files += [OUT / "cap_inputs.json", folder / "small.py"]
    return {p.name: digest(p) for p in files}


def load_stage(family, stage):
    saved = json.loads((OUT / family / stage / "result.json").read_text(encoding="utf8"))
    if saved["run_id"] != run_id(family):
        raise ValueError("数据或代码已变动，请从开发阶段重新开始")
    return saved


def verify_prefix(family, folder, name, current):
    """每日净值与已结交易必须和上一次截断回放逐一一致。"""
    previous = json.loads((OUT / family / folder / f"{name}.json").read_text(encoding="utf8"))
    n = len(previous["days"])
    if any(previous[k] != current[k][:n] for k in ("days", "equity")):
        raise ValueError("延长窗口改变了过去日净值")
    if previous["trades"] != [t for t in current["trades"] if t["exit"] <= previous["days"][-1]]:
        raise ValueError("延长窗口改变了过去交易")


def run(family, stage, fetch=False):
    if stage == "develop":
        names = CANDIDATES[family]
        start, end = START, DEV_END
    elif stage == "select":
        development = load_stage(family, "develop")
        names = development["shortlist"]
        start, end = "20250101", SELECT_END
    elif stage == "verify":
        selection = load_stage(family, "select")
        names = [selection["selected"]]
        start, end = "20260101", END
    else:
        raise ValueError(stage)
    p = load(end)
    if p.days[-1] != end:
        raise ValueError("交易日窗口不完整")
    signals = (shortlist if family == "D01" else small.shortlist)(p, end)
    limits = Limits(p.days, fetch)
    out = OUT / family / stage
    results = {}
    for name in names:
        result = scenario(p, signals, limits, name)
        if stage != "develop":
            verify_prefix(family, "develop" if stage == "select" else "select", name, result)
        results[name] = metrics(result, start, end)
        save(out / f"{name}.json", result)
        print(stage, name, results[name], flush=True)
    summary = {"run_id": run_id(family), "stage": stage, "window": [start, end], "period": results}
    if stage == "develop":
        summary["shortlist"] = shortlist_names(results)
    elif stage == "select":
        name = choose(development["period"], results)
        summary.update(selected=name, valid=passes(results[name]))
    else:
        full = metrics(result, START, END)
        annual = {str(year): metrics(result, f"{year}0101", f"{year}1231") for year in range(2022, 2027)}
        stress = scenario(p, signals, limits, name, shock=True)
        save(out / "double_slippage.json", stress)
        doubled = metrics(stress, START, END)
        realized = sorted(t["account_pct"] for t in result["trades"])
        trimmed = 100 * (math.prod(1 + x / 100 for x in realized[:-3]) - 1)
        checks = dict(select=selection["valid"], verify=passes(results[name]),
                      drawdown=full["drawdown_pct"] <= 30, trim=trimmed > 0,
                      stress=doubled["net_pct"] > 0)
        summary.update(selected=name, checks=checks, qualified=all(checks.values()), annual=annual,
                       full=full, double_slippage=doubled, closed_drop_best3_pct=trimmed,
                       final_position=result["position"], skips=result["skips"])
    summary["downloaded_limit_files"] = sorted(limits.loaded)
    save(out / "result.json", summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("family", choices=tuple(CANDIDATES))
    parser.add_argument("stage", choices=("develop", "select", "verify"))
    parser.add_argument("--fetch-limits", action="store_true", help="缺官方价格上下限时向已配置的行情源补查")
    args = parser.parse_args()
    run(args.family, args.stage, args.fetch_limits)
