"""只比较预先指定的开发和筛选阶段，冻结前不读取任何复核期组合结果。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .common import BOOK, OUT, PRIMARY, RULE, describe, digest, read, save, schema
from .grid import collect

METRICS = (
    "total",
    "cagr",
    "dd",
    "closed",
    "wins",
    "entry_days",
    "positive_years",
    "worst_year",
    "ex_best",
    "win",
)


def score(df, train):
    n = df.closed.to_numpy(float)
    w = df.wins.to_numpy(float)
    z = 1.645
    rate = w / np.maximum(n, 1)
    lower = (w + z * z / 2 - z * np.sqrt(w * (1 - rate) + z * z / 4)) / (n + z * z)
    dd = df.dd.to_numpy(float)
    annual = df.cagr.to_numpy(float)
    worst = df.worst_year.to_numpy(float)
    raw = (
        np.minimum(annual, 80)
        + 0.6 * (lower * 100 - 50)
        - 0.65 * dd
        + 0.2 * np.clip(worst, -40, 30)
    )
    raw[n == 0] = -100
    gates = [
        n >= (90 if train else 20),
        df.entry_days.to_numpy() >= (45 if train else 12),
        rate >= (0.50 if train else 0.48),
        dd <= (35 if train else 28),
        df.total.to_numpy() > 0,
    ]
    if train:
        gates.append(df.positive_years.to_numpy() >= 2)
    return raw, np.sum(gates, axis=0), len(gates)


def paired(stage, w, training):
    # 只从两个相同行序的结果取交集，防止不同日期或不同参数误配。
    out = None
    vals = []
    passed = None
    for src in PRIMARY:
        a = collect(stage, src, w, [*RULE, *METRICS])
        if out is None:
            out = a[list(RULE)].copy()
            passed = np.zeros(len(a), np.int8)
        elif not out[list(RULE)].equals(a[list(RULE)]):
            raise ValueError("两个来源的组合次序不同")
        raw, ok, num = score(a, training)
        vals.append(raw)
        passed += ok.astype(np.int8)
        for k in ("total", "dd", "win", "closed", "entry_days"):
            out[f"{src}_{k}"] = a[k]
        del a
    out["cross"] = 0.7 * np.minimum(*vals) + 0.3 * np.maximum(*vals)
    out["passed"] = passed
    out["ok"] = passed == num * 2
    if training:
        by = list(RULE[:-2])
        out["neighbor"] = out.groupby(by, sort=False).cross.transform("median")
        out["stable"] = 0.7 * out.cross + 0.3 * out.neighbor
    return out


def ordered(df, field, allow_fallback):
    if df.ok.any():
        return df.loc[df.ok].sort_values(field, ascending=False, kind="stable")
    if not allow_fallback:
        return df.iloc[:0]
    return df.sort_values(["passed", field], ascending=False, kind="stable")


def shortlist():
    dev = paired("grid", "train", True)
    dev.to_parquet(OUT / "grid_scores.parquet", index=False, compression="zstd")
    opt = ordered(dev, "stable", True)
    books = opt.drop_duplicates(list(BOOK)).copy()
    books = books.groupby(["event", "entry", "market"], sort=False).head(3)
    books = books.groupby("event", sort=False).head(24).reset_index(drop=True)
    books.to_csv(OUT / "shortlist.csv", index=False, encoding="utf-8-sig")
    print("第一轮", len(dev), int(dev.ok.sum()), "独立选股条件", len(books), flush=True)
    save(
        OUT / "stage1.json",
        dict(
            schema=schema(),
            count=len(dev),
            passing=int(dev.ok.sum()),
            books=len(books),
            shortlist_hash=digest(OUT / "shortlist.csv"),
        ),
    )
    return books


def finalists():
    dev = paired("refine", "train", True)
    dev.to_parquet(OUT / "refine_scores.parquet", index=False, compression="zstd")
    opt = ordered(dev, "stable", True)
    chosen = opt.groupby(list(BOOK), sort=False).head(5).copy()
    chosen["refine_id"] = chosen.index
    # 分组回放按 event 依次进行，同组内保持原有网格顺序。
    chosen = chosen.sort_index().reset_index(drop=True)
    chosen.to_parquet(OUT / "finalists.parquet", index=False)
    print("第二轮", len(dev), int(dev.ok.sum()), "入围行", len(chosen), flush=True)
    save(
        OUT / "stage2.json",
        dict(
            schema=schema(),
            count=len(dev),
            passing=int(dev.ok.sum()),
            finalists=len(chosen),
            finalists_hash=digest(OUT / "finalists.parquet"),
        ),
    )
    return chosen


def freeze():
    dev = pd.read_parquet(OUT / "finalists.parquet")
    sel = paired("screen", "select", False)
    if not dev[list(RULE)].equals(sel[list(RULE)]):
        raise ValueError("筛选期回放行序变化")
    tbl = dev.join(sel.drop(columns=list(RULE)).add_prefix("sel_"))
    tbl["pass_both"] = tbl.ok & tbl.sel_ok
    tbl["final_score"] = 0.65 * tbl.stable + 0.35 * tbl.sel_cross
    tbl["passed_count"] = tbl.passed + tbl.sel_passed
    tbl = tbl.sort_values(
        ["pass_both", "passed_count", "final_score", "refine_id"],
        ascending=[False, False, False, True],
        kind="stable",
    )
    tbl.to_csv(OUT / "selection.csv", index=False, encoding="utf-8-sig")
    row = tbl.iloc[0]
    rule = {k: int(row[k]) for k in RULE}
    lock = dict(
        schema=schema(),
        rule=rule,
        description=describe(rule),
        score=float(row["final_score"]),
        rank_id=int(row["refine_id"]),
        passed=bool(row.pass_both) and read(OUT / "stage1.json")["passing"] > 0,
        count=len(tbl),
        passing=int(tbl.pass_both.sum()),
        evidence={
            name: digest(OUT / name)
            for name in (
                "shortlist.csv",
                "finalists.parquet",
                "selection.csv",
                "stage1.json",
                "stage2.json",
            )
        },
    )
    path = OUT / "frozen.json"
    if path.exists() and read(path)["rule"] != rule:
        raise ValueError("本地已有不同的冻结规则，拒绝覆盖")
    save(path, lock)
    print(
        "筛选通过",
        lock["passing"],
        "/",
        len(tbl),
        "冻结",
        lock["description"],
        flush=True,
    )
    return lock
