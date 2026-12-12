"""P01 固定两项单变量试验。逐日行业、已观测代理/概念、完整预热、单仓逐日盯市。"""

import argparse
import os
import pickle

from config import v7
from config.fees import report_roundtrip_pct
from research.rebuild import v7_frontier as study
from research.rebuild import v7_ma_exit as frozen
from research.rebuild.verify_factorial_direct import run
from scripts.v7_nav import build_nav


OUT = study.ROOT / "reports/audit_20261212"
CASES = {"observed": {}, "gap3": {"abort_open_gap": 3.0}, "tail0": {"tail30_max": 0.0}}


def replay(name):
    if os.environ.get("ENTRY_MODE", "open") != "open":
        raise ValueError("只支持次日开盘撮合")
    OUT.mkdir(parents=True, exist_ok=True)
    run(
        v7.FACTORIAL_BUY_PROFILE,
        v7.FACTORIAL_SELL_PROFILE,
        OUT / f"{name}.json",
        sector_source="fine-pit",
        warmup_mode="live",
        risk_index=v7.FACTORIAL_RISK_INDEX,
        prehistory_dir=study.ROOT / "data/backtest/v7_prehistory_20220104",
        concept_members="observed",
        fine_proxies="observed",
        entry_overrides=CASES[name],
    )


def summarize():
    with frozen.MARKET.open("rb") as fh:
        market = pickle.load(fh)
    results = {}
    for name, overrides in CASES.items():
        report = study.read(OUT / f"{name}.json")
        trades, meta = report["trades"], report["meta"]
        required = (
            dict(
                sector_source="fine-pit",
                fine_proxies="observed",
                concept_members="observed",
                abort_open_gap=v7.ABORT_OPEN_GAP_PCT,
                tail30_max=v7.TAIL30_MAX,
                min_list_days=v7.MIN_LIST_DAYS,
                warmup_mode="live",
            )
            | overrides
        )
        if (
            any(meta["params"][k] != v for k, v in required.items())
            or not meta["prehistory"]
        ):
            raise ValueError(f"{name} 参数或预热数据不符")
        if any(not t["d"] <= t["exit_signal_date"] < t["x"] for t in trades):
            raise ValueError(f"{name} 违反 T+1 或信号先后顺序")
        fee = report_roundtrip_pct(report)
        nav = build_nav(
            trades,
            market,
            open_positions=report["open_positions"],
            start=meta["start"],
            end=meta["end"],
            cost_pct=fee,
            curve_decimals=None,
        )
        periods = study.periods(
            nav, trades, fee, frozen.PERIODS | {"late": ("20250101", "20261204")}
        )
        results[name] = dict(
            overrides=overrides,
            fee_pct=fee,
            periods=periods,
            open_at_end=len(report["open_positions"]),
            tail_missing=meta["tail30_missing_candidates"],
            price_bounds=meta["price_bounds"],
            drop_best=nav["closed_net_drop_best_pct"],
        )
        print(name, periods)
    study.save(OUT / "summary.json", results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "case", choices=[*CASES, "summary", "all"], nargs="?", default="all"
    )
    selected = parser.parse_args().case
    for case in CASES:
        if selected in ("all", case):
            replay(case)
    if selected in ("all", "summary"):
        summarize()
