"""Paired rule ablations at fixed baseline thresholds and MA settings."""
import csv
import itertools
import math
from pathlib import Path

import numpy as np

from config.fees import report_roundtrip_pct
from research.rebuild import entry_factorial as entry
from research.rebuild import exit_factorial as exit_grid
from research.rebuild import v7_frontier as study
from research.rebuild import v7_ma_exit as ma
from research.rebuild.v7_ma_joint import account_scores, profile


OUT = entry.OUT.parent
BUY = entry.CONTROL
SELL = exit_grid.BASELINE


def write_table(path, rows):
    with Path(path).open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def run():
    ids, matrix, aliases = entry.load_entries()
    by_name = {name: i for i, group in enumerate(aliases) for name in group}
    grid = exit_grid.ExitGrid()
    fee = report_roundtrip_pct(study.read(ma.BASE))
    # Keep price, amount, ranking and mandatory broader breakout filters fixed.
    buys = [f"d{mask:02x}_" + BUY.split("_", 1)[1] for mask in range(256)]
    weak_bit = 1 << ma.RULES.index("sector_weak")
    sells = [f"m{mask:02d}_w{2 if mask & weak_bit else 0}__off__off" for mask in range(64)]
    choices = matrix[[by_name[n] for n in buys]]
    scores = np.zeros((64, len(buys), 4, 3))
    for mask, name in enumerate(sells):
        scores[mask] = account_scores(choices, *grid.endpoint(name, ids, fee))
    minimum = math.ceil(2 * scores[-1, 0, -1, 1] / 3)
    count_rows = []
    for keep_buy, keep_sell in itertools.product(range(9), range(7)):
        bm = [m for m in range(256) if 8 - m.bit_count() == keep_buy]
        sm = [m for m in range(64) if m.bit_count() == keep_sell]
        block = scores[np.ix_(sm, bm)].reshape(-1, 4, 3)
        enough = block[block[:, -1, 1] >= minimum]
        item = dict(optional_buy_count=keep_buy, ordinary_sell_count=keep_sell, combinations=len(block),
                    min_full_trades=minimum, enough_trades=len(enough))
        for label, idx in (("full", 3), ("2026", 2)):
            rows = enough[:, idx]
            wins = rows[rows[:, 1] > 0]
            item[f"{label}_median_net_pct"] = round(np.median(100*np.expm1(rows[:, 0])), 4) if len(rows) else None
            item[f"{label}_median_win_pct"] = round(np.median(100*wins[:, 2]/wins[:, 1]), 4) if len(wins) else None
        count_rows.append(item)
    write_table(OUT / "ablation_counts.csv", count_rows)
    # Matched pairs over all other on/off choices. This checks whether the
    # sign of a deletion at the default also tends to recur in other subsets.
    paired_rows = []
    for side, rules in (("buy", tuple(entry.entry.DELETIONS)), ("sell", ma.RULES)):
        for bit, rule in enumerate(rules):
            keep = [i for i in range(256 if side == "buy" else 64) if bool(i & (1 << bit)) == (side == "sell")]
            drop = [i ^ (1 << bit) for i in keep]
            a = (scores[:, keep] if side == "buy" else scores[keep]).reshape(-1, 4, 3)
            b = (scores[:, drop] if side == "buy" else scores[drop]).reshape(-1, 4, 3)
            covered = (a[:, 3, 1] >= minimum) & (b[:, 3, 1] >= minimum)
            record = dict(side=side, rule=rule, possible=len(a), both_at_least_91=int(covered.sum()))
            for label, p in (("full", 3), ("2026", 2)):
                ok = covered & (a[:, p, 1] > 0) & (b[:, p, 1] > 0)
                left, right = a[ok, p], b[ok, p]
                net_diff = 100 * (np.expm1(right[:, 0]) - np.expm1(left[:, 0]))
                win_diff = 100 * (right[:, 2] / right[:, 1] - left[:, 2] / left[:, 1])
                record[f"{label}_pairs"] = len(left)
                record[f"{label}_both_better"] = int(((net_diff > 1e-8) & (win_diff > 1e-8)).sum())
                record[f"{label}_median_net_diff_pp"] = round(float(np.median(net_diff)), 4)
                record[f"{label}_median_win_diff_pp"] = round(float(np.median(win_diff)), 4)
            paired_rows.append(record)
    write_table(OUT / "ablation_pairs.csv", paired_rows)
    cases = [("reference", BUY, SELL, scores[63, 0])]
    for bit, reason in enumerate(entry.entry.DELETIONS):
        m = 1 << bit
        cases.append((reason, buys[m], SELL, scores[63, m]))
    for bit, reason in enumerate(ma.RULES):
        m = 63 ^ (1 << bit)
        cases.append((f"no_{reason}", BUY, sells[m], scores[m, 0]))
    dep, terms = grid.endpoint(SELL, ids, fee)
    for stock, sector in itertools.product(entry.entry.STATES, repeat=2):
        if (stock == "any") == (sector == "any"):
            continue
        name = "__".join((BUY.split("__")[0], stock, sector))
        case = f"stock_{stock}" if sector == "any" else f"industry_{sector}"
        cases.append((case, name, SELL, account_scores(matrix[[by_name[name]]], dep, terms)[0]))
    rows = []
    for case, buy, sell, score in cases:
        row = dict(change=case, buy=buy, sell=sell)
        for period, metrics in profile(score).items():
            for k, v in metrics.items():
                row[f"{period}_{k}"] = v
        rows.append(row)
    write_table(OUT / "ablation.csv", rows)
    print(f"{len(rows)} paired comparisons plus {sum(r['combinations'] for r in count_rows)} fixed-threshold subsets")


if __name__ == "__main__":
    run()
