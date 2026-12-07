"""Reconstruct selected grid accounts with explicit shares and uninvested cash.

Run after the grid has been scored and summarized:
    python -m research.rebuild.factorial_detail core
    python -m research.rebuild.factorial_detail families
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
from pathlib import Path

import numpy as np

from research.rebuild import factorial_scan as scan
from research.rebuild import v7_frontier as study
from research.rebuild import v7_frontier_diagnostics as diagnostics


def replay(order_row, underlying, weights, keys, grid, sell, same_open=True):
    orders = [(int(i), keys[int(underlying[i])]) for i in order_row if i]
    lots = grid.lots(sell, {key for _, key in orders})
    closed, opened = [], []
    available = ""
    for oid, key in orders:
        day, code = key
        if day < available or (not same_open and day == available) or key not in lots:
            continue
        t = dict(lots[key])
        weight = float(weights[oid])
        if not 0 < weight <= 1:
            raise ValueError(f"Invalid invested fraction {weight} for {key}")
        if "x" not in t:
            if weight != 1:
                t["weight"] = weight
            opened.append(t)
            break
        if not day <= t["exit_signal_date"] < t["x"]:
            raise ValueError(f"Invalid exit chronology for {key}")
        t["weight"] = weight
        closed.append(t)
        available = t["x"]
    return closed, opened


def daily_account(days, closes, closed, opened, fee):
    """Value invested shares and residual cash separately, including at year ends."""
    keep = 1 - fee / 100
    if not 0 < keep <= 1:
        raise ValueError(f"Invalid cost {fee}")
    side = math.sqrt(keep)
    entries = {t["d"]: t for t in [*closed, *opened]}
    exits = {t["x"]: t for t in closed}
    if len(entries) != len(closed) + len(opened) or len(exits) != len(closed):
        raise ValueError("Multiple entries or exits at the same open")
    cash, shares, mark, holding = 1., 0., 0., None
    curve = np.empty(len(days))
    wins = np.zeros(len(days), dtype=int)
    count = np.zeros(len(days), dtype=int)
    for i, day in enumerate(days):
        if day in exits:
            trade = exits[day]
            if holding != trade["c"]:
                raise ValueError(f"Unmatched sale on {day}")
            cash += shares * trade["exit_px"] * side
            shares, holding = 0., None
            count[i] = 1
            wins[i] = trade["exit_px"] / trade["entry_px"] * keep > 1
        if day in entries:
            if holding is not None:
                raise ValueError(f"Occupied account on {day}")
            trade = entries[day]
            holding, mark = trade["c"], trade["entry_px"]
            stake = cash * trade.get("weight", 1.)
            shares = stake * side / mark
            cash -= stake
        if holding is not None:
            close = closes[holding][i]
            if np.isfinite(close) and close > 0:
                mark = float(close)
        curve[i] = cash + shares * mark
    return curve, wins, count


def segments(days, curve, wins, count, cuts):
    edges = [0, *(int(c) + 1 for c in cuts)]
    bounds = dict(zip(("train", "2025", "2026"), zip(edges[:-1], edges[1:]), strict=True))
    bounds["full"] = (0, len(days))
    results = {}
    for name, (a, b) in bounds.items():
        start_nav = curve[a-1] if a else 1.
        path = np.r_[start_nav, curve[a:b]]
        n, w = int(count[a:b].sum()), int(wins[a:b].sum())
        results[name] = dict(net=round(100*(path[-1]/start_nav-1), 5), n=n, wins=w,
                             win=round(100*w/n, 5) if n else None,
                             dd=round(100*max(1-path/np.maximum.accumulate(path)), 5))
    return results


def check_scores(raw, curve, wins, count, cuts):
    np.testing.assert_allclose(np.log(curve[cuts]), raw["log_nav"], rtol=0, atol=1e-10)
    for series, field in ((wins, "wins"), (count, "n")):
        np.testing.assert_array_equal(np.diff(np.r_[0, np.cumsum(series)[cuts]]), raw[field])


def family_labels():
    from research.rebuild.factorial_families import FAMILIES, OUT
    labels = {}
    for family in FAMILIES:
        tape = study.read(OUT / (family + ".json"))
        for r in tape["rows"]:
            labels.setdefault((r["buy_day"], r["code"]), []).append((family, r))
    return labels


def annotate_families(buy, closed, opened, labels):
    from research.rebuild.v7_alignment_entry import allowed
    names, s, i = buy.split("__")
    enabled = set(names.split("+"))
    for t in [*closed, *opened]:
        options = [(name, row) for name, row in labels[t["d"], t["c"]]
                   if name in enabled and allowed(row["stock"], s) and allowed(row["industry"], i)]
        name, _ = max(options, key=lambda pair: pair[1]["rank"])
        weight = .5 if name == "A" else 1.
        if weight != t.get("weight", 1.):
            raise ValueError(f"Attribution disagrees with the investment fraction: {buy}, {t}")
        t["family"] = name
        t["t"] = name if name in ("A", "B", "C") else "B"


def analyze(group, roles):
    folder = scan.OUT / group
    design = study.read(folder / "design.json")
    ids, matrix, aliases, underlying, weights, grid, control = scan.read_book(group)
    with gzip.open(folder / "aliases.json.gz", "rt", encoding="utf8") as fh:
        if json.load(fh) != aliases:
            raise ValueError("Order-schedule aliases have changed since the scan")
    if (design["days"] != grid.days or design["sell"] != list(grid.specs)
            or design["baseline_buy"] != control or design["baseline_sell"] != grid.baseline):
        raise ValueError("Calendar or grid definitions have changed")
    specs = {"control": {"buy": control, "sell": grid.baseline}, **roles}
    if (specs["control"]["buy"], specs["control"]["sell"]) != (control, grid.baseline):
        raise ValueError("The control role must be the registered baseline")
    sell_index = {name: i for i, name in enumerate(design["sell"])}
    buy_index = {name: i for i, names in enumerate(aliases) for name in names}
    keys = {i: key for key, i in ids.items()}
    scores = np.load(folder / "scores.npy", mmap_mode="r")
    if scores.shape != (len(sell_index), len(aliases)):
        raise ValueError(f"Scores shape mismatch: {scores.shape}")
    fee = design["cost_pct"]
    holdout = int(grid.cuts[1]) + 1
    draws = diagnostics.sampled_days(len(grid.days) - holdout)
    labels = family_labels() if group == "families" else None
    diagnostics_by_role = {}
    summaries = {}
    dest = folder / "details"
    dest.mkdir(exist_ok=True)
    for role, cfg in specs.items():
        if not role or Path(role).name != role:
            raise ValueError(f"Invalid role for file name: {role}")
        buy, sell = cfg["buy"], cfg["sell"]
        col, row = buy_index[buy], sell_index[sell]
        orders = matrix[col]
        closed, opened = replay(orders, underlying, weights, keys, grid, sell)
        if labels is not None:
            annotate_families(buy, closed, opened, labels)
        curve, wins, n = daily_account(grid.days, grid.closes, closed, opened, fee)
        check_scores(scores[row, col], curve, wins, n, grid.cuts)
        periods = segments(grid.days, curve, wins, n, grid.cuts)
        independent = (np.diff(np.log(np.r_[1., curve]))[holdout:], wins[holdout:], n[holdout:])
        diagnostics_by_role[role] = independent
        paired = diagnostics.compare(diagnostics_by_role["control"], independent, draws)
        stressed = daily_account(grid.days, grid.closes, closed, opened, fee + .2)
        alternative = replay(orders, underlying, weights, keys, grid, sell, same_open=False)
        delayed = daily_account(grid.days, grid.closes, *alternative, fee)
        trade_growth = sorted(1 + t["weight"] * (t["exit_px"] / t["entry_px"] * (1-fee/100) - 1)
                              for t in closed)
        result = dict(buy=buy, sell=sell, periods=periods, open_end=len(opened),
                      half_allocation=sum(t.get("weight", 1.) == .5 for t in [*closed, *opened]),
                      stress={"plus_0_2pp": segments(grid.days, *stressed, grid.cuts),
                              "no_same_open_rotation": segments(grid.days, *delayed, grid.cuts)},
                      paired_2026=paired,
                      drop_best_closed={str(k): round(100*(math.prod(trade_growth[:-k])-1), 4)
                                        for k in (1, 3, 5, 10) if len(closed) > k},
                      score_reproduced=True)
        summaries[role] = result
        study.save(dest / (role + ".json"), dict(**result, days=grid.days, net_nav=curve.tolist(),
                                                trades=closed, open_positions=opened))
    return summaries


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=("core", "families"))
    parser.add_argument("roles", type=Path, nargs="?", help="Optional JSON object keyed by role")
    args = parser.parse_args()
    roles = (study.read(args.roles) if args.roles else
             study.read(scan.OUT / args.group / "summary.json")["selected"])
    analyze(args.group, roles)
