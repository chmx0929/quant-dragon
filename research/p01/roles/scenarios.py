"""对单仓和三仓的两套 5.5% 方案使用相同的建库、价格和开盘异常情景。"""

from __future__ import annotations

from copy import copy
from unittest.mock import patch
import gc
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from research.concept_roles.rotation import pools, robust
from research.concept_roles.rotation.common import END, POOLS, panel, window, save
from research.subjective.corelab import pricing
from research.subjective.corelab.common import reprice
from . import group, allocation, portfolio, reconstruct, study, substitution
from .resilience import FOLDER


def replay(p, assets, r, key, source, books=None):
    normal = portfolio.setup(p, assets, r, "standard")
    x, z = reconstruct.inputs(p, assets, r, False)
    replace = substitution.trader(x, z)
    out = []
    for prefix, y, rank in (
        ("", normal, allocation.lists),
        ("strong-", replace, substitution.choices),
    ):
        for target in ("linked", "entry"):
            bids = rank(y, target)
            for slots in (1, 3):
                q = allocation.run(y, target, bids, slots, 1.0, *window(p))
                label = f"{prefix}{target}-{source}-{slots}"
                if books is not None:
                    books[label] = q
                out.append(
                    dict(
                        scenario=key,
                        method=prefix + target,
                        slots=slots,
                        source=source,
                        **q.metrics(label),
                    )
                )
    return out


def rerun(p, assets, source, key, opts):
    w, r, _ = pools.detect(p, source, **opts)
    with patch.object(pools, "load", return_value=(w, r)):
        reg = group.registry(p, source)
    return replay(p, assets, reg, key, source)


def main():
    study.check_lock()
    FOLDER.mkdir(exist_ok=True)
    p = panel(END)
    assets = portfolio.make_inputs(p, END)
    books = {}
    results = []
    for source in POOLS:
        results.extend(
            replay(p, assets, group.registry(p, source), "original", source, books)
        )
    data = robust.executions(books)
    mask, info = robust.confirm_auctions(p, data)
    data.to_csv(FOLDER / "auction_sides.csv", encoding="utf-8-sig", index=False)
    save(FOLDER / "auction_sources.json", info)
    comparisons = []
    for key, part in data.groupby("case"):
        row = dict(case=key, n=len(part))
        for name in ("official", "proxy"):
            row[name + "_matches"] = int((part[name] == "一致").sum())
            row[name + "_absent"] = int((part[name] == "未覆盖").sum())
            row[name + "_different"] = int((part[name] == "价格差异").sum())
            row[name + "_missing"] = int((part[name] == "无有效记录").sum())
        comparisons.append(row)
    pd.DataFrame(comparisons).to_csv(
        FOLDER / "auction_counts.csv", encoding="utf-8-sig", index=False
    )
    for name, blocked in mask.items():
        alt = copy(p)
        alt.buy = p.buy & ~blocked
        alt.sell = p.sell & ~blocked
        prices = portfolio.make_inputs(alt, END)
        for source in POOLS:
            reg = group.registry(alt, source)
            results.extend(replay(alt, prices, reg, name, source))
        del prices, reg, alt
    del books
    for source in POOLS:
        for key, opts in robust.VARIANTS.items():
            results.extend(rerun(p, assets, source, key, opts))
            gc.collect()
            print(source, key, len(results), flush=True)
    p.factor = pricing.factor_from_ref(p)[0]
    reprice(p)
    assets = portfolio.make_inputs(p, END)
    for source in POOLS:
        results.extend(rerun(p, assets, source, "ref", {}))
    d = pd.DataFrame(results)
    for name in ("pools", "price", "auction"):
        baseline = pd.read_csv(robust.FOLDER / f"{name}.csv")
        for row in baseline[
            baseline.case.isin(["lower-peer-550-19", "lower-theme-550-19"])
        ].itertuples():
            scenario = row.test.removeprefix("block_")
            if scenario == "base":
                scenario = "original"
            same = d[
                (d.scenario == scenario)
                & (d.method == "linked")
                & (d.slots == 1)
                & (d.source == row.source)
            ].iloc[0]
            if not np.allclose(
                [same.total, same.dd, same.win],
                np.array([row.full_total, row.full_dd, row.full_win]) * 100,
                rtol=0,
                atol=1e-7,
            ):
                raise ValueError("不能还原同条件单仓 " + scenario)
    d.to_csv(FOLDER / "scenarios.csv", encoding="utf-8-sig", index=False)
    print("情景交叉核对完毕", len(d))


if __name__ == "__main__":
    with threadpool_limits(limits=1, user_api="blas"):
        main()
