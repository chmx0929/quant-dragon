"""H01 缩量区间预注册对照。固定日期、单一分界、只读行情，同一批快照生成两套独立单仓组合。"""

from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from config import fees, huimaqiang as H, v7  # noqa: E402
from research.huimaqiang import huimaqiang_portfolio as model  # noqa: E402
from research.huimaqiang import huimaqiang_scan as scan  # noqa: E402

START, SPLIT, END = "20220104", "20250101", "20261211"
LOW, HIGH = 1 / 3, 2 / 3
REPORT = ROOT / "reports/optimization_20261212/hmq/volume_band.json"


def research_scanner():
    """只将私有扫描器的缩量上限扩展至 2/3。复用正式回放，不修改共享配置或原始快照。"""
    spec = spec_from_file_location("hmq_research_scan", scan.__file__)
    private = module_from_spec(spec)
    spec.loader.exec_module(private)
    private.H = SimpleNamespace(**{k: v for k, v in vars(H).items() if k.isupper()})
    private.H.VOL_SHRINK_RATIO = HIGH
    return private


def scan_union(data):
    if (
        H.VOL_SHRINK_RATIO != LOW
        or H.ENTRY_TIME != "14:50"
        or model.FILL_TIME != "14:51"
    ):
        raise ValueError("H01 基准参数已变动，请单独核验旧实验")
    if START not in data.di or END not in data.di:
        raise ValueError("本地交易日未覆盖完整试验区间")
    return research_scanner().replay_range(data, START, END)


def band(hit):
    """与原 scanner 一样用千元成交额直接比较，恰为 1/3 仍归基准。"""
    amount, reference = hit["snap_amount_k"], hit["amountD"]
    if not scan.positive(amount, reference) or amount > reference * HIGH:
        raise ValueError("信号不属于预注册的成交额范围")
    return "baseline" if amount <= reference * LOW else "moderate"


def stress(rows):
    """只变更已平仓交易的计费或样本权重，不重排仓位。"""
    closed = [row for row in rows if row["exit_date"]]
    gross, doubled = [], []
    for row in closed:
        multiple = row["exit_px"] / row["basis"]
        gross.append(dict(row, ret=100 * (multiple - 1)))
        cost = (
            fees.round_trip_pct(H.INITIAL_CAPITAL, row["code"]) / 100
            + 2 * fees.SLIPPAGE
        )
        ret = 100 * (multiple * (1 - cost) - 1)
        doubled.append(dict(row, ret=ret))
    best = sorted(range(len(closed)), key=lambda i: closed[i]["ret"], reverse=True)[:3]
    remaining = [row for i, row in enumerate(closed) if i not in best]
    return {
        "gross": model.summarize(gross),
        "double_slippage": model.summarize(doubled),
        "drop_best_three": model.summarize(remaining) if remaining else None,
    }


def run_arm(hits, execute):
    """连续排仓，跨段交易只计入全期。后段与前段沿用原 H01 切分定义。"""
    rows, counts = model.portfolio(hits, execute, lambda hit: True)
    before = [row for row in rows if row["exit_date"] and row["exit_date"] < SPLIT]
    after = [row for row in rows if row["entry_date"] >= SPLIT]
    return {
        "signals": len(hits),
        "skips": counts,
        "full": model.summarize(rows),
        "before": model.summarize(before),
        "after": model.summarize(after),
        "cross_split": len(rows) - len(before) - len(after),
        **stress(rows),
        "trades": rows,
    }


def checks(baseline, moderate):
    """使用未舍入值。已实现回撤是非正数，越接近零越好。"""
    result = {
        "at_least_30": moderate["full"]["closed"] >= 30,
        "drawdown": moderate["full"]["realized_mdd_pct"]
        >= baseline["full"]["realized_mdd_pct"],
    }
    for key in ("before", "after"):
        ref, exp = baseline[key], moderate[key]
        result[key + "_at_least_10"] = exp["closed"] >= 10
        result[key + "_positive_and_higher"] = exp["net_pct"] > max(0.0, ref["net_pct"])
        result[key + "_higher_win"] = (
            ref["win_pct"] is not None
            and exp["win_pct"] is not None
            and exp["win_pct"] > ref["win_pct"]
        )
    return result


def main():
    allowed, reason = v7.research_allowed(END, "tuning")
    if not allowed:
        raise ValueError(reason)
    data = scan.Data()
    hits, meta = scan_union(data)
    if meta["n_incomplete_snapshots"] or meta["n_no_minute"]:
        raise ValueError(f"候选分钟缺失，无法完整比较 {meta}")
    print("共同扫描范围", meta, flush=True)

    def execute(hit):
        trade = model.simulate(data, hit, END)
        if trade is not None:
            trade["amount_ratio"] = hit["snap_amount_k"] / hit["amountD"]
        return trade

    arms = {}
    for name in ("baseline", "moderate"):
        selected = [h for h in hits if band(h) == name]
        arms[name] = run_arm(selected, execute)
        print(name, arms[name]["full"], flush=True)
    verdict = checks(arms["baseline"], arms["moderate"])
    result = {
        "strategy": H.STRATEGY_ID,
        "range": [START, END],
        "split": SPLIT,
        "ratio_bounds": [LOW, HIGH],
        "source": data.freshness(),
        "union": meta,
        "arms": arms,
        "checks": verdict,
        "passed": all(verdict.values()),
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    print(REPORT)


if __name__ == "__main__":
    main()
