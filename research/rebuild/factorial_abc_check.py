"""Reconcile combined family B+C+A with native --types ABC and no sell overrides."""
import argparse
from collections import Counter
import math
import pickle
import subprocess
import sys

import numpy as np

from config.fees import report_roundtrip_pct
from research.rebuild import factorial_detail as detail
from research.rebuild import factorial_families as families
from research.rebuild import exit_factorial as exits
from research.rebuild import v7_ma_exit as frozen


OUT = families.OUT
OFFICIAL = OUT / "official_abc.json"
ARCHIVE = OUT / "details/abc.json"
BUY = "B+C+A__any__any"


def direct_curve(report, days):
    """Compound whole-account balances by lot, carrying idle capital in cash."""
    fee = report_roundtrip_pct(report)
    if frozen.digest(frozen.MARKET) != frozen.MARKET_SHA:
        raise ValueError("Frozen market differs")
    with frozen.MARKET.open("rb") as fp:
        market = pickle.load(fp)
    if days != sorted(d for d in market if report["meta"]["start"] <= d <= report["meta"]["end"]):
        raise ValueError("Calendar differs")
    lookup = {day: i for i, day in enumerate(days)}
    result = np.ones(len(days))
    balance = 1.
    full_cost = 1 - fee / 100
    for lot in report["trades"] + report["open_positions"]:
        code, begin = lot["c"], lookup[lot["d"]]
        end = lookup[lot["x"]] if "x" in lot else len(days)
        w = lot.get("weight", .5 if lot["t"] == "A" else 1.)
        if w != (.5 if lot["t"] == "A" else 1.):
            raise ValueError(f"Unexpected native weight at {lot['d']}")
        cash = balance * (1-w)
        price = lot["entry_px"]
        shares = balance*w*math.sqrt(full_cost)/price
        for k in range(begin, end):
            observed = (market[days[k]].get(code) or {}).get("close")
            if observed and observed > 0 and math.isfinite(observed):
                price = observed
            result[k] = cash + shares*price
        if "x" in lot:
            balance = cash + shares*lot["exit_px"]*math.sqrt(full_cost)
            result[end:] = balance
    return result


def reconcile():
    actual, merged = (families.study.read(path) for path in (OFFICIAL, ARCHIVE))
    if actual["meta"]["params"] != families.study.read(families.entry.BASE)["meta"]["params"] | {"types": "ABC"}:
        raise ValueError("Official ABC report changed parameters besides types")
    if (merged["buy"], merged["sell"]) != (BUY, exits.BASELINE):
        raise ValueError("Merged-family profile differs")
    expected_curve = direct_curve(actual, merged["days"])
    recorded_curve = np.array(merged["net_nav"])
    differences = []
    for field in ("trades", "open_positions"):
        a = actual[field]
        b = [{k: v for k, v in lot.items() if k != "family"} for lot in merged[field]]
        if field == "open_positions":
            for lot in a:
                if lot["t"] == "A":
                    lot.setdefault("weight", .5)
        if a != b:
            differences.append(dict(field=field, native_count=len(a), merged_count=len(b), first=next(
                (dict(native=left, merged=right) for left, right in zip(a, b) if left != right), None)))
    closed = actual["trades"]
    opened = actual["open_positions"]
    diff = np.abs(expected_curve-recorded_curve)
    ok = not differences and bool(np.allclose(expected_curve, recorded_curve, rtol=1e-12, atol=1e-12))
    result = dict(matched=ok, buy=BUY, sell=exits.BASELINE, native_types="ABC", n_closed=len(closed),
                  n_open=len(opened), by_type=dict(Counter(t["t"] for t in closed)),
                  half_weight_entries=[t["d"] for t in closed + opened if t["t"] == "A"],
                  account_days=len(expected_curve), max_abs_daily_nav_difference=float(diff.max()),
                  official_wealth=float(expected_curve[-1]), merged_wealth=float(recorded_curve[-1]),
                  periods=merged["periods"], differences=differences,
                  official_sha256=frozen.digest(OFFICIAL), merged_sha256=frozen.digest(ARCHIVE),
                  market_sha256=frozen.MARKET_SHA)
    families.study.save(OUT / "official_abc_verification.json", result)
    if not ok:
        raise ValueError(f"Native ABC differs. See {OUT / 'official_abc_verification.json'}")
    print(f"{len(closed)} closed, {len(opened)} open, {len(result['half_weight_entries'])} half-weight entries")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "reconcile"))
    if parser.parse_args().action == "run":
        args = frozen.frozen_args(families.study.read(families.entry.BASE), {"types": "ABC"})
        with (OUT / "official_abc.log").open("w", encoding="utf8") as log:
            subprocess.run([sys.executable, "-X", "utf8", "-m", "research.rebuild.topdown_v9",
                            *args, "--out", str(OFFICIAL)], cwd=families.entry.ROOT, stdout=log,
                           stderr=subprocess.STDOUT, check=True)
        detail.analyze("families", {"abc": dict(buy=BUY, sell=exits.BASELINE)})
    reconcile()
