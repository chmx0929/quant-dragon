"""Turnover-based entry-size sensitivity for five frozen one-position accounts."""
import csv
import math
import pickle

from config.fees import report_roundtrip_pct
from research.rebuild import entry_factorial as entry
from research.rebuild import factorial_families as families
from research.rebuild import v7_frontier as study
from research.rebuild import v7_ma_exit as frozen
from research.rebuild.verify_extended_factorial import capacity_scenarios
from scripts.v7_nav import build_nav


ROOT = entry.OUT.parent
PROFILES = {
    "baseline": ROOT / "core/details/control.json",
    "stock_bull_7_28_56": ROOT / "official/stock_bull_7_28_56.json",
    "core_time_selected": ROOT / "core/details/time_selected.json",
    "core_full_double": ROOT / "core/details/full_double.json",
    "extended_families_full_win": ROOT / "extended_families/details/full_win.json",
}


def run():
    if frozen.digest(frozen.MARKET) != frozen.MARKET_SHA:
        raise ValueError("Market differs from frozen daily prices")
    paths = [frozen.TAPE, *(families.OUT / (name + ".json") for name in families.FAMILIES)]
    means = {}
    for path in paths:
        source = study.read(path)
        if (source.get("cache_sha256") or source.get("market_sha256")) != frozen.MARKET_SHA:
            raise ValueError(f"Candidate tape market differs: {path}")
        for row in source["rows"]:
            k, value = (row["buy_day"], row["code"]), row["mean_amount"]
            if not math.isfinite(value) or value <= 0 or means.setdefault(k, value) != value:
                raise ValueError(f"Invalid or conflicting prior mean turnover: {k}")
    fee = report_roundtrip_pct(study.read(frozen.BASE))
    with frozen.MARKET.open("rb") as fp:
        market = pickle.load(fp)
    days = sorted(d for d in market if "20220104" <= d <= "20261204")
    result = dict(initial_yuan=1_000_000, market_sha256=frozen.MARKET_SHA, cost_roundtrip_pct=fee,
                  basis="Entry share notional capped at 1% or 5% of mean yuan turnover on five sessions "
                        "preceding the signal close. Remaining cash earns zero. One position. "
                        "Original entry, exits, A half allocation and proportional fees retained.",
                  tape_sha256={str(p.relative_to(families.entry.ROOT)): frozen.digest(p) for p in paths},
                  profiles={})
    flat = []
    for name, path in PROFILES.items():
        batch = study.read(path)
        closed, opened = batch["trades"], batch["open_positions"]
        if "net_nav" in batch:
            if list(batch["days"]) != days:
                raise ValueError(f"Calendar differs for {name}")
            nav = batch
        else:
            nav = build_nav(closed, market, open_positions=opened, cost_pct=fee,
                            start=days[0], end=days[-1], curve_decimals=None)
        periods = study.periods(nav, closed, fee, frozen.PERIODS)
        runs = capacity_scenarios(closed, opened, means, fee, market, days, periods)
        runs["unrestricted"] = dict(clipped_entries=0, periods=periods)
        for setting, stats in runs.items():
            for p, metrics in stats["periods"].items():
                flat.append(dict(profile=name, limit=setting, period=p, total_clipped_entries=stats["clipped_entries"],
                                 **metrics))
        result["profiles"][name] = dict(source=path.relative_to(ROOT).as_posix(), sha256=frozen.digest(path),
                                        entries=len(closed)+len(opened), half_entries=sum(
                                            t.get("weight", .5 if t["t"] == "A" else 1.) == .5
                                            for t in closed+opened), scenarios=runs)
    folder = ROOT / "capacity"
    study.save(folder / "scenarios.json", result)
    with (folder / "periods.csv").open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(flat[0]))
        writer.writeheader()
        writer.writerows(flat)
    print(folder / "scenarios.json")


if __name__ == "__main__":
    run()
