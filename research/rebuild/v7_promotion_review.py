"""Replay the previously selected full-period return leader without tuning its rules."""
import argparse
import pickle
from pathlib import Path

from config.fees import report_roundtrip_pct
from research.rebuild import entry_factorial as entries
from research.rebuild import exit_factorial as exits
from research.rebuild import v7_alignment_entry as alignment
from research.rebuild import v7_frontier as study
from research.rebuild import v7_ma_exit as frozen
from research.rebuild.verify_factorial_direct import run
from scripts.v7_nav import build_nav


OUT = study.ROOT / "reports/v7_forward_validation"
GRID = study.ROOT / "reports/v7_factorial"


def compare(mode, prehistory):
    winner = study.read(GRID / "union_summary.json")["selected"]["unrestricted_net"]
    cases = {"train_net": (entries.CONTROL, exits.BASELINE, 0),
             "stock_bull_7_28_56": (entries.CONTROL.replace("__any__any", "__bull_7_28_56__any"), exits.BASELINE, 0),
             "full_net": (winner["buy"], winner["sell"], winner["risk_index"])}
    folder = OUT / mode
    folder.mkdir(parents=True, exist_ok=True)
    options = {}
    if mode in ("prehistory", "observed"):
        if not prehistory:
            raise ValueError("完整交易窗口需要 --prehistory-dir")
        options["prehistory_dir"] = prehistory
    if mode == "observed":
        options.update(sector_source="fine-pit", fine_proxies="observed", concept_members="observed")
    reports = {}
    for label, (buy, sell, risk) in cases.items():
        if mode == "legacy" and label != "full_net":
            path = alignment.BASE if label == "train_net" else GRID / "official/stock_bull_7_28_56.json"
        else:
            path = folder / (label + ".json")
            run(buy, sell, path, warmup_mode="legacy" if mode == "legacy" else "live",
                risk_index=risk, **options)
        reports[label] = path
    with frozen.MARKET.open("rb") as file:
        market = pickle.load(file)
    summary = dict(mode=mode, accounts={}, market_sha256=frozen.MARKET_SHA,
                   winner={"buy": winner["buy"], "sell": winner["sell"], "risk": winner["risk"]})
    for label, path in reports.items():
        report = study.read(path)
        meta = report["meta"]
        trades, held = report["trades"], report["open_positions"]
        fee = report_roundtrip_pct(report)
        if any(not (t["d"] <= t["exit_signal_date"] < t["x"]) for t in trades):
            raise ValueError(f"{label} 包含提前或同日执行的卖单")
        nav = build_nav(trades, market, open_positions=held, start=meta["start"], end=meta["end"],
                        cost_pct=fee, curve_decimals=None)
        periods = study.periods(nav, trades, fee, frozen.PERIODS | {
            str(y): (f"{y}0101", f"{y}1231") for y in (2022, 2023, 2024)})
        exit_dates = {t["x"] for t in trades}
        summary["accounts"][label] = dict(path=str(path.relative_to(study.ROOT)), sha256=frozen.digest(path),
                                          periods=periods, open_at_end=len(held), cost_roundtrip_pct=fee,
                                          same_open=sum(t["d"] in exit_dates for t in trades + held),
                                          warmup=meta.get("warmup"), data_coverage=meta.get("sector_coverage"))
        if label == "full_net" and mode == "legacy":
            archived = study.read(GRID / winner["grid"] / "details/unrestricted_net.json")
            # Compare every fill price, reason, stock, date and pending position with the independent grid replay.
            if trades != archived["trades"] or held != archived["open_positions"]:
                raise ValueError("正式内核逐笔结果与原全期冠军不一致")
            if periods["full"] != archived["periods"]["full"]:
                raise ValueError("正式内核全期净收益/胜率/回撤与归档不一致")
            summary["accounts"][label]["archived_trades_verified"] = len(trades)
    study.save(folder / "comparison.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("legacy", "warmup", "prehistory", "observed"))
    parser.add_argument("--prehistory-dir", type=Path)
    args = parser.parse_args()
    for label, account in compare(args.mode, args.prehistory_dir)["accounts"].items():
        print(label, account["periods"]["full"])
