"""对事先冻结的单一规则进行复核。其他策略只作补充。不提供换参接口。"""

from __future__ import annotations

import gc

import pandas as pd

from . import candidates, coverage, evidence, features, grid, verify
from .common import (
    COST,
    END,
    OUT,
    PERIODS,
    POOLS,
    SCREEN,
    START,
    TRAIN,
    panel,
    read,
    save,
    window,
)
from .stats import Result, benchmark

ACCOUNTS = OUT / "accounts"


def review_checks(stats):
    eligible = read(OUT / "frozen.json")["qualified"]

    def find(case, part):
        return stats[(stats.case == case) & (stats["slice"] == part)].iloc[0]

    sample = find("locked-peer", "reset-review")
    ref = find("locked-theme", "reset-review")
    life = find("locked-peer", "full")
    p01 = Result.load(OUT / "p01/standard").metrics("P01")
    gates = dict(
        qualified=eligible,
        n=sample.closed >= 20,
        days=sample.entry_days >= 12,
        win=sample.win >= 55,
        dd=sample.dd <= 20,
        net=sample.total > 0,
        drop=sample.ex_best > 0,
        theme=ref.total > 0,
        beats_total=life.total > p01["total"],
        beats_win=life.win > p01["win"],
        beats_dd=life.dd < p01["dd"],
        double=find("locked-peer", "double").total > 0,
    )
    return dict(
        gates={k: bool(v) for k, v in gates.items()}, passed=bool(all(gates.values()))
    )


def compare_search(summary, phase, source):
    m = read(OUT / "frozen.json")
    path = OUT / f"detail_{phase}.parquet"
    ref = pd.read_parquet(
        path,
        columns=[
            f"{source}_{field}"
            for field in ("total", "dd", "closed", "wins", "entry_days")
        ],
    ).iloc[m["row"]]
    for k in ("total", "dd", "closed", "wins", "entry_days"):
        actual = summary[k] / (100 if k in ("total", "dd") else 1)
        verify.demand(
            abs(ref[f"{source}_{k}"] - actual) < 1e-6,
            f"明细与扫描不一致 {source} {phase} {k}",
        )


def main():
    locked = grid.locked()
    versions = coverage.rules_by_year()
    policies = {"locked": locked, "coverage": versions[2026]}
    archive = dict(prefix=verify.prefix_pools(), ledgers={}, accounts={}, benchmark={})
    check = {}
    rows = []
    for until in (TRAIN, SCREEN, END):
        p = panel(until)
        z = features.prepare(p)
        for kind in POOLS:
            info = candidates.library(p, kind)
            for variant, rule in policies.items():
                case = f"{variant}-{kind}"
                book = candidates.book(z, info, rule)
                a, b = window(p, START, until)
                full = evidence.expose(z, info, rule, a, b, book=book)
                verification = verify.ledger(p, info, full, rule, book)
                archive["ledgers"][f"{case}_{until}"] = verification
                if until != END:
                    check[case, until] = full
                    continue
                archive["accounts"][case] = [
                    verify.prefix(full, check[case, d]) for d in (TRAIN, SCREEN)
                ]
                full.save(ACCOUNTS / case)
                evidence.daily_names(z, info, rule, book, a, b).to_parquet(
                    ACCOUNTS / case / "names.parquet", index=False
                )
                rows.extend(full.sliced(case))
                for label, (start, end) in PERIODS.items():
                    if label == "full":
                        continue
                    lft, rgt = window(p, start, end)
                    short = evidence.expose(z, info, rule, lft, rgt, book=book)
                    short.save(ACCOUNTS / case / label)
                    archive["ledgers"][f"{case}_{label}"] = verify.ledger(
                        p, info, short, rule, book
                    )
                    row = short.metrics(case)
                    rows.append(dict(slice=f"reset-{label}", **row))
                    if label in ("train", "screen") and variant == "locked":
                        compare_search(row, label, kind)
                for label, fee in (("free", 0.0), ("double", COST + 0.003)):
                    alt = evidence.expose(z, info, rule, a, b, cost=fee, book=book)
                    rows.append(dict(slice=label, **alt.metrics(case, cost=fee)))
                print(case, "ledger", verification, flush=True)
            if until == END:
                for y, rule in versions.items():
                    lo, hi = window(p, f"{y}0101", min(f"{y}1231", END))
                    tag = f"walk-{kind}-{y}"
                    book = candidates.book(z, info, rule)
                    live = evidence.expose(z, info, rule, lo, hi, book=book)
                    archive["ledgers"][tag] = verify.ledger(p, info, live, rule, book)
                    live.save(ACCOUNTS / tag)
                    rows.append(dict(slice=f"walk-{y}", **live.metrics(tag)))
            del info
        if until == END:
            for tag, (start, end) in PERIODS.items():
                archive["benchmark"][tag] = benchmark(p, *window(p, start, end))
        del z, p
        gc.collect()
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "accounts.csv", index=False, encoding="utf-8-sig")
    archive.update(review_checks(df))
    save(OUT / "review.json", archive)
    print(archive["gates"])
    print(
        df[
            df.slice.isin(("full", "reset-review", "double", "recent47", "reset-short"))
        ][
            [
                "case",
                "slice",
                "total",
                "closed",
                "win",
                "dd",
                "exposure",
                "entry_days",
                "ex_best",
            ]
        ]
        .round(2)
        .to_string(index=False)
    )


if __name__ == "__main__":
    main()
