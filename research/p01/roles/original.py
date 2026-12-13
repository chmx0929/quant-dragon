"""原 P01 的三个价格边界均不动，独立保留角色变化的账户和逐笔同伴证据。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import (
    COST,
    END,
    PERIODS,
    POOLS,
    panel,
    save,
    window,
)
from . import conditioned, explain, group, integrity, portfolio, report, study

FOLDER = conditioned.FOLDER / "original"
EVIDENCE = FOLDER / "evidence"


def evaluate(x, assets):
    grid = study.grid(source=x.source).set_index(["pool", "buy", "sell"])
    results, details, days, pairs = [], [], [], []
    p = x.p
    for pool, sell in product([0, 12], [0, 8, 39, 19]):
        key = f"orig-{x.source}-{pool}-4-{sell}"
        spec = pool, 4, sell
        q = portfolio.single(x, spec, *window(p))
        integrity.audit_ledger(x, spec, q)
        ref = grid.loc[spec]
        base = report.value(q, key, "full")
        parts = [base] + [r for r in q.sliced(key) if r["slice"] != "full"]
        q.save(FOLDER / key)
        for phase in ["review", "short", "stress"]:
            fee = COST + (0.003 if phase == "stress" else 0)
            scope = window(p, *PERIODS["full" if phase == "stress" else phase])
            piece = portfolio.single(x, spec, *scope, cost=fee)
            if phase != "stress":
                piece.save(FOLDER / key / phase)
            parts.append(
                report.value(
                    piece, key, "double" if phase == "stress" else "reset-" + phase, fee
                )
            )
        for item, stage in zip(
            [base, *parts[-3:]], ["full", "review", "short", "stress"], strict=True
        ):
            if not np.allclose(
                [item["closed"], item["wins"], item["total"] / 100, item["dd"] / 100],
                [ref[stage + "_" + col] for col in ["closed", "wins", "total", "dd"]],
                rtol=0,
                atol=1e-8,
            ):
                raise ValueError("原价格条件账户与原网格不一致 " + key + " " + stage)
        results.extend(
            dict(source=x.source, pool=pool, buy=4, sell=sell, **r) for r in parts
        )
        if sell == 19:
            trades, observations = explain.examine(
                p, x, assets, q, key, bounds=(6.0, 99.0, 9.5)
            )
            details.extend(trades)
            days.extend(observations)
        if sell == 0:
            pairs.extend(
                dict(case=key, **r)
                for r in report.matched_sells(x, q, spec, [0, 1, 2, 3, 6, 7, 8, 19, 39])
            )
    return results, details, days, pairs


def main():
    study.check_lock()
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    p = panel(END)
    assets = portfolio.make_inputs(p, END)
    tables = {"accounts": [], "trades": [], "days": [], "paired": []}
    for source in POOLS:
        x = portfolio.setup(p, assets, group.registry(p, source), "standard")
        for name, rows in zip(tables, evaluate(x, assets), strict=True):
            tables[name].extend(rows)
    for name, rows in tables.items():
        frame = pd.DataFrame(rows)
        if name in ["trades", "days"]:
            frame.to_parquet(EVIDENCE / (name + ".parquet"), index=False)
            frame = frame.rename(columns=explain.TITLES)
        folder = FOLDER if name == "accounts" else EVIDENCE
        frame.to_csv(folder / (name + ".csv"), encoding="utf-8-sig", index=False)
        print(name, len(rows))
    save(
        FOLDER / "checks.json",
        dict(verified=True, rows={k: len(v) for k, v in tables.items()}),
    )


if __name__ == "__main__":
    main()
