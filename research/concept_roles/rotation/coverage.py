"""补充探索。沿用粗表，以每年样本和更换单一参数的稳定性筛选，另做逐年向前验证。"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from numba import set_num_threads

from . import account, candidates, features, grid, rules
from .common import OUT, POOLS, SCREEN, digest, panel, read, save, window

DEST = OUT / "coverage"
YEARS = (2022, 2023, 2024, 2025)
KEEP = (
    "total",
    "dd",
    "closed",
    "wins",
    "entry_days",
    "ex_best_day",
    "exposure",
    "blocked_sell",
)
FORM = (*grid.STRUCTURE, *grid.COARSE)
SHAPE = tuple(len(x) for x in FORM)


def code_at(indices):
    return np.column_stack(
        [
            np.array(vals)[i]
            for vals, i in zip(FORM, np.unravel_index(indices, SHAPE), strict=True)
        ]
    )


def annual():
    """全量重启。按年读出的组合指标只用于该年结束后的排序。"""
    p = panel(SCREEN)
    z = features.prepare(p)
    periods = [
        window(p, max(grid.START, f"{year}0101"), f"{year}1231") for year in YEARS
    ]
    for source in POOLS:
        info = candidates.library(p, source)
        result = grid.run(
            z, info, grid.table(grid.STRUCTURE), grid.table(grid.COARSE), periods
        )
        for year, arr in zip(YEARS, result, strict=True):
            d = pd.DataFrame({k: arr[:, account.FIELDS.index(k)] for k in KEEP})
            d.to_parquet(DEST / f"{source}_{year}.parquet", index=False)
        del result, info


def neighborhood(score):
    """保持其他轴，仅变动角色、年龄、排序、市场、开盘、仓数、退出中的一个。"""
    x = score.reshape(SHAPE)
    y = np.zeros_like(x)
    for i in (1, 2, 4, 5, 7, 9, 10):
        y += np.mean(x, axis=i, keepdims=True) / 7
    return y.ravel()


def select(through):
    if through not in YEARS or through < 2023:
        raise ValueError("至少两个完整年")
    ok = np.ones(np.prod(SHAPE), bool)
    stacked = []
    for source in POOLS:
        months = []
        fields = None
        for y in YEARS:
            if y > through:
                break
            f = pd.read_parquet(DEST / f"{source}_{y}.parquet")
            if fields is None:
                fields = f[["closed", "entry_days", "wins"]].copy()
            else:
                fields += f[["closed", "entry_days", "wins"]]
            win = f.wins / f.closed.clip(lower=1)
            ok &= ((f.closed >= 15) & (f.entry_days >= 8) & (f.dd <= 0.30)).to_numpy()
            # 抑制小样本极值、单日暴涨、波动和每年仅成交几次的方案。
            shrink = np.minimum(f.closed / 30, f.entry_days / 15).clip(0.0, 1.0)
            raw = (
                60 * np.log1p(f.total.clip(-0.7, 2.0))
                + 40 * np.log1p(f.ex_best_day.clip(-0.7, 2.0))
                + 80 * (win - 0.50)
                - 70 * f.dd
            )
            months.append((raw * shrink - 30 * (1 - shrink)).to_numpy())
        ok &= (
            (fields.closed >= len(months) * 30)
            & (fields.entry_days >= len(months) * 15)
            & (fields.wins >= fields.closed * 0.52)
        ).to_numpy()
        stacked.append(np.stack(months))
    arr = np.stack(stacked)
    weak = 0.7 * arr.min(axis=0) + 0.3 * arr.mean(axis=0)
    score = 0.6 * weak.mean(axis=0) + 0.4 * weak.min(axis=0)
    near = neighborhood(score)
    final = 0.60 * score + 0.40 * near
    ids = np.flatnonzero(ok)
    if not len(ids):
        raise ValueError(f"截至 {through} 无足够交易的结构")
    ranked = ids[np.argsort(-final[ids], kind="stable")]
    spec = pd.DataFrame(code_at(ranked), columns=rules.AXES)
    spec["row"] = ranked
    spec["raw"] = score[ranked]
    spec["neighbor"] = near[ranked]
    spec["score"] = final[ranked]
    spec.to_parquet(DEST / f"ranking_{through}.parquet", index=False)
    idx = int(ranked[0])
    terms = rules.Rule(*code_at([idx])[0].tolist())
    return dict(
        year=through,
        valid=len(ranked),
        row=idx,
        score=float(final[idx]),
        rule=vars(terms),
        terms=terms.terms(),
    )


def lock():
    grid.locked()
    DEST.mkdir(exist_ok=True, parents=True)
    path = DEST / "frozen.json"
    if path.exists():
        raise FileExistsError("补充规则已经冻结")
    recipe = {
        "design": digest(OUT / "design.json"),
        "logic": digest(Path(__file__)),
        "periods": YEARS,
        "purpose": "探索，按年覆盖，禁止超出 2025 年",
    }
    save(DEST / "plan.json", recipe)
    annual()
    chosen = [select(y) for y in YEARS[1:]]
    save(
        path,
        dict(
            versions=chosen,
            plan=digest(DEST / "plan.json"),
            files={p.name: digest(p) for p in sorted(DEST.glob("*.parquet"))},
        ),
    )
    print(chosen, flush=True)


def rules_by_year():
    d = read(DEST / "frozen.json")
    plan = read(DEST / "plan.json")
    if (
        digest(DEST / "plan.json") != d["plan"]
        or plan["logic"] != digest(Path(__file__))
        or plan["design"] != digest(OUT / "design.json")
    ):
        raise ValueError("补充规则版本不符")
    return {x["year"] + 1: rules.Rule(**x["rule"]) for x in d["versions"]}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--threads", type=int, default=8)
    opts = cli.parse_args()
    set_num_threads(opts.threads)
    lock()
