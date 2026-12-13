"""对已看过的历史，报告整片参数分布、邻域和跨年重启。入选只能产生观察假设。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import coverage, history, rules
from .common import POOLS, save

HIST = history.HIST


def rank(experiment):
    side = []
    for source in POOLS:
        full = history.read_stats(experiment, source, "full")
        win = full.wins / full.closed.clip(lower=1)
        annual = []
        passes = []
        for y in history.YEARS:
            part = history.read_stats(
                experiment,
                source,
                y,
                fields=["total", "wins", "closed", "entry_days", "ex_best_day"],
            )
            annual.append(part.total.to_numpy())
            passes.append(((part.entry_days >= 6) & (part.closed >= 12)).to_numpy())
            if y == 2026:
                last = part.total
                lastwin = part.wins / part.closed.clip(lower=1)
                last_ex = part.ex_best_day
        del part
        values = np.stack(annual)
        years = (values > 0).sum(axis=0)
        worst = values.min(axis=0)
        stable = np.all(passes, axis=0)
        active = (full.closed >= 125) & (full.entry_days >= 60) & stable
        sufficient = (
            (full.total > 0)
            & (full.dd <= 0.25)
            & (win >= 0.53)
            & (years >= 4)
            & (worst >= -0.12)
        )
        sustained = (last > 0) & (lastwin >= 0.50) & (last_ex > 0)
        target = (years == 5) & (win >= 0.55) & (full.dd <= 0.20)
        score = (
            20 * np.log1p(full.total.clip(-0.95, 15))
            + 80 * (win - 0.50)
            - 75 * full.dd
            + 30 * worst.clip(-0.5, 0.5)
            + 10 * full.ex_best_day.clip(-1, 1)
        )
        side.append(
            dict(
                active=active,
                passed=sufficient,
                recent=sustained,
                target=target,
                n=full.closed,
                days=full.entry_days,
                win=win,
                dd=full.dd,
                total=full.total,
                worst=worst,
                good=years,
                last=last,
                last_win=lastwin,
                ex=full.exposure,
                score=score,
            )
        )
    a, b = side
    tab = pd.DataFrame(
        {
            k: np.minimum(a[k], b[k])
            for k in ("n", "days", "win", "total", "worst", "last", "last_win", "good")
        }
    )
    tab["dd"] = np.maximum(a["dd"], b["dd"])
    for k, src in zip(POOLS, side, strict=True):
        for col in ("total", "dd", "win", "n", "ex", "last"):
            tab[k + "_" + col] = src[col]
    enough = a["active"] & b["active"]
    stable = enough & a["passed"] & b["passed"]
    recent = stable & a["recent"] & b["recent"]
    ideal = recent & a["target"] & b["target"]
    tab["tier"] = (
        enough.astype(int) + stable.astype(int) + recent.astype(int) + ideal.astype(int)
    )
    local = 0.70 * np.minimum(a["score"], b["score"]) + 0.15 * (a["score"] + b["score"])
    tab["own"] = local
    tab["neighbor"] = coverage.neighborhood(local.to_numpy())
    tab["score"] = 0.60 * local + 0.40 * tab.neighbor
    tab["row"] = np.arange(len(tab))
    tab.to_parquet(HIST / f"{experiment}_ratings.parquet", index=False)
    stats = []
    for i, selector in enumerate((tab.tier >= 0, enough, stable, recent, ideal)):
        sub = tab[selector]
        stats.append(
            dict(
                experiment=experiment,
                tier=i,
                n=len(sub),
                both_positive=int((sub.total > 0).sum()),
                both_win55=int((sub.win >= 0.55).sum()),
                both_won2026=int((sub["last"] > 0).sum()),
                median_total=float(sub.total.median()) if len(sub) else None,
                median_win=float(sub.win.median()) if len(sub) else None,
                median_dd=float(sub.dd.median()) if len(sub) else None,
            )
        )
    ordered = tab[tab.tier > 0].sort_values(
        ["tier", "score", "row"], ascending=[False, False, True]
    )
    out = ordered.head(5000).reset_index(drop=True)
    key = pd.DataFrame(coverage.code_at(out.row.to_numpy()), columns=rules.AXES)
    combined = pd.concat([key, out], axis=1)
    combined.to_csv(
        HIST / f"{experiment}_first5000.csv", index=False, encoding="utf-8-sig"
    )
    first = combined.iloc[0]
    top = rules.Rule(*(int(first[k]) for k in rules.AXES))
    print(experiment, stats, first.to_dict(), top.terms(), flush=True)
    return stats, dict(
        rule=vars(top),
        terms=top.terms(),
        score=float(first.score),
        tier=int(first.tier),
        row=int(first.row),
    )


def main():
    rows = []
    nominees = {}
    for k in ("base", "safety"):
        result, top = rank(k)
        rows.extend(result)
        nominees[k] = top
    save(
        HIST / "nominees.json",
        dict(
            role="历史描述，禁止据此更改主检验结果",
            nominees=nominees,
            distribution=rows,
        ),
    )
    pd.DataFrame(rows).to_csv(HIST / "tiers.csv", index=False)


if __name__ == "__main__":
    main()
