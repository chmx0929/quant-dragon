"""Paired V7 sector-definition sensitivity using archived SW2 membership and prices.

python -m research.rebuild.factorial_sector_check run
python -m research.rebuild.factorial_sector_check summarize
"""
import argparse
import csv
import os
import pickle
import subprocess
import sys

from config.fees import report_roundtrip_pct
from research.rebuild import entry_factorial as entries
from research.rebuild import exit_factorial as exits
from research.rebuild import v7_frontier as study
from research.rebuild import v7_frontier_diagnostics as diagnostics
from research.rebuild import v7_ma_exit as frozen
from research.rebuild.v7_sector_panel import PUBLISHED_SNAPSHOT
from scripts.v7_nav import build_nav


OUT = entries.OUT.parent / "sector_sensitivity"
SOURCE = "sw2-etf-pit"
PROFILES = {"control": entries.CONTROL,
            "stock_bull_7_28_56": entries.CONTROL.replace("__any__any", "__bull_7_28_56__any")}


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    for role, profile in PROFILES.items():
        with (OUT / (role + ".log")).open("w", encoding="utf8") as log:
            subprocess.run([sys.executable, "-X", "utf8", "-m", "research.rebuild.verify_factorial_direct",
                            "--buy", profile, "--sell", exits.BASELINE, "--sector-source", SOURCE,
                            "--out", str(OUT / (role + ".json"))],
                           cwd=entries.entry.ROOT, env=dict(os.environ, V7_SECTOR_SNAPSHOT=str(PUBLISHED_SNAPSHOT)),
                           stdout=log, stderr=subprocess.STDOUT, check=True)
    summarize()


def summarize():
    if frozen.digest(frozen.MARKET) != frozen.MARKET_SHA:
        raise ValueError("Frozen market differs")
    with frozen.MARKET.open("rb") as fp:
        market = pickle.load(fp)
    state = {"sector_source": SOURCE, "sector_snapshot": str(PUBLISHED_SNAPSHOT),
             "sector_snapshot_sha256": frozen.digest(PUBLISHED_SNAPSHOT), "market_sha256": frozen.MARKET_SHA,
             "profiles": {}}
    daily = {}
    rows = []
    for role, slug in PROFILES.items():
        path = OUT / (role + ".json")
        report = study.read(path)
        meta = report["meta"]
        pair = meta["factorial_pair"]
        if (pair["buy"], pair["sell"], meta["params"]["sector_source"]) != (slug, exits.BASELINE, SOURCE):
            raise ValueError("Unexpected sector sensitivity profile")
        if role == "control":
            fixed = meta["params"], meta["sector_coverage"]
        elif fixed != (meta["params"], meta["sector_coverage"]):
            raise ValueError("Changed common kernel parameters or sector universe")
        fee = report_roundtrip_pct(report)
        trades = report["trades"]
        opened = report["open_positions"]
        nav = build_nav(trades, market, open_positions=opened, cost_pct=fee,
                        start=meta["start"], end=meta["end"], curve_decimals=None)
        windows = frozen.PERIODS | {str(y): (f"{y}0101", f"{y}1231") for y in (2022, 2023, 2024)}
        periods = study.periods(nav, trades, fee, windows)
        exits_by_day = {t["x"]: t for t in trades}
        same_open = [dict(day=t["d"], old=exits_by_day[t["d"]]["c"], new=t["c"])
                     for t in trades + opened if t["d"] in exits_by_day]
        if any(t["d"] >= t["x"] for t in trades):
            raise ValueError("Nonpositive holding interval")
        state["profiles"][role] = dict(buy=slug, report_sha256=frozen.digest(path), periods=periods,
                                       same_open_rotations=same_open, open_end=len(opened),
                                       cost_roundtrip_pct=fee, sector_coverage=meta["sector_coverage"])
        dates, daily[role], _ = diagnostics.day_stats(report, market, fee, frozen.PERIODS["2026"])
        rows.extend(dict(role=role, period=p, **metrics) for p, metrics in periods.items())
    state["paired_2026"] = diagnostics.compare(daily["control"], daily["stock_bull_7_28_56"],
                                               diagnostics.sampled_days(len(dates)))
    study.save(OUT / "summary.json", state)
    with (OUT / "periods.csv").open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(OUT / "summary.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "summarize"))
    if parser.parse_args().action == "run":
        run()
    else:
        summarize()
