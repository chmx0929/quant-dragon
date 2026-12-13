"""全期回看表仅作收益和稳健性描述，与冻结后复核分开。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from .census import evidence
from .common import DICT, OUT, PRIMARY, RULE, describe, digest, read, save
from .selection import score

YEARS = [str(y) for y in range(2022, 2027)]
GATE_KEYS = (
    "closed",
    "entry_days",
    "win",
    "dd",
    "ex_best",
    "positive_years",
    "worst_year",
    "each_year",
)
CONCISE = (
    "total",
    "win",
    "dd",
    "closed",
    "entry_days",
    "open",
    "exposure",
    "cagr",
    "ex_best",
    "positive_years",
    "worst_year",
    "each_year",
    "2026_total",
    "2026_closed",
    "2026_win",
    "short_total",
    "short_closed",
    "short_win",
    "writeoffs",
)


def variants(path):
    x = pd.read_parquet(path)
    for tag in ("2026", "short"):
        x[tag + "_win"] = x[tag + "_wins"] * 100 / x[tag + "_closed"].replace(0, np.nan)
    x["each_year"] = x[[y + "_closed" for y in YEARS]].min(axis=1)
    gates = pd.DataFrame(
        dict(
            closed=x.closed >= 150,
            entry_days=x.entry_days >= 75,
            win=x.win >= 55,
            dd=x.dd <= 35,
            ex_best=x.ex_best > 0,
            positive_years=x.positive_years >= 4,
            worst_year=x.worst_year >= -15,
            each_year=x.each_year >= 15,
        )
    )
    ranked = score(x, True)[0]
    return x, ranked, gates.sum(axis=1).astype("int8")


def aligned(stage, ev, inputs):
    raw = []
    flags = []
    metrics = []
    a = None
    for src in PRIMARY:
        path = OUT / f"history_{stage}_{src}_{ev}.parquet"
        if path.name not in inputs or inputs[path.name]["sha256"] != digest(path):
            raise ValueError("明细已改变")
        d, base, passes = variants(path)
        raw.append(base)
        flags.append(passes)
        if a is None:
            a = d[list(RULE)].copy()
            a["stage"] = int(stage == "refine")
        elif not a[list(RULE)].equals(d[list(RULE)]):
            raise ValueError("全期参数次序不符")
        metrics.append(d[list(CONCISE)].copy().add_prefix(src + "_"))
        del d
    a["checks"] = flags[0] + flags[1]
    a["qualified"] = a.checks == 2 * len(GATE_KEYS)
    a["cross"] = 0.7 * np.minimum(*raw) + 0.3 * np.maximum(*raw)
    return pd.concat([a, *metrics], axis=1)


def tag_index(df, r):
    hits = np.flatnonzero(
        np.logical_and.reduce([df[k].to_numpy() == r[k] for k in RULE])
    )
    if len(hits) != 1:
        raise ValueError(f"规则出现 {len(hits)} 次")
    return int(hits[0])


def dimensions(df):
    """前六轴按完整网格评价。下单调整只在每个入围选池上用完整90×54种组合评价。"""
    settings = pd.read_csv(OUT / "shortlist.csv")[list(RULE[:6])]
    parts = [
        df[df.stage == 0],
        df.merge(settings, on=list(RULE[:6]), validate="many_to_one"),
    ]
    rows = []
    for k in RULE:
        data = parts[int(k in ("day", "limit", "cool", "slots", "exit"))]
        for val, subset in data.groupby(k, sort=True):
            group = subset[(subset.sw_closed >= 75) & (subset.fine_closed >= 75)]
            row = dict(
                dimension=k,
                option=int(val),
                label=DICT[k][int(val)] if DICT[k] else str(val),
                n=len(subset),
                liquid=len(group),
                pass_all=int(subset.qualified.sum()),
            )
            for src in PRIMARY:
                for key in (
                    "total",
                    "win",
                    "dd",
                    "closed",
                    "2026_total",
                    "short_total",
                ):
                    row[src + "_" + key] = group[src + "_" + key].median()
            row.update(
                both_positive=int(
                    ((group.sw_total > 0) & (group.fine_total > 0)).sum()
                ),
                both_recent=int(
                    ((group.sw_2026_total > 0) & (group.fine_2026_total > 0)).sum()
                ),
                return_p90=group.floor_total.quantile(0.9),
            )
            rows.append(row)
    return pd.DataFrame(rows)


def ranking(threads=1):
    lock = evidence()
    inputs = read(OUT / "census.json")["files"]
    pairs = []
    for ev, stage in product(range(4), ("grid", "refine")):
        if f"history_{stage}_sw_{ev}.parquet" in inputs:
            pairs.append(aligned(stage, ev, inputs))
            print("已读", ev, stage, flush=True)
    df = pd.concat(pairs, ignore_index=True)
    del pairs
    if df.duplicated(list(RULE)).any():
        raise ValueError("还有重复参数")
    df["floor_win"] = np.minimum(df.sw_win, df.fine_win)
    df["floor_total"] = np.minimum(df.sw_total, df.fine_total)
    df["peak_dd"] = np.maximum(df.sw_dd, df.fine_dd)
    df["neighbors"] = df.groupby(list(RULE[:-2]), sort=False).cross.transform("median")
    df["history_score"] = 0.7 * df.cross + 0.3 * df.neighbors
    wide = df[
        (df.sw_closed >= 150)
        & (df.fine_closed >= 150)
        & (df.sw_entry_days >= 75)
        & (df.fine_entry_days >= 75)
    ]
    pick = df[df.checks == df.checks.max()].sort_values(
        ["history_score", *RULE], ascending=[False] + [True] * len(RULE)
    )
    ids = {
        "frozen": tag_index(df, lock["rule"]),
        "balanced": int(pick.index[0]),
        "return": int(df.sw_total.idxmax()),
        "win": int(wide.floor_win.idxmax()),
    }
    df.to_parquet(OUT / "comparison.parquet", index=False, compression="zstd")
    how = dimensions(df)
    how.to_csv(OUT / "dimensions.csv", index=False, encoding="utf-8-sig")
    table = df.loc[list(ids.values())].copy()
    table.insert(0, "label", list(ids.keys()))
    table.to_csv(OUT / "leaders.csv", index=False, encoding="utf-8-sig")
    selected = {}
    for k, i in ids.items():
        rule = {a: int(df.at[i, a]) for a in RULE}
        selected[k] = dict(id=i, rule=rule, desc=describe(rule))
    pick.iloc[:200].to_csv(OUT / "history_top.csv", index=False, encoding="utf-8-sig")
    med = wide[wide.qualified]
    save(
        OUT / "leaders.json",
        dict(
            count=len(df),
            qualified=int(df.qualified.sum()),
            best_checks=int(df.checks.max()),
            enough=len(wide),
            both_positive=int(((wide.sw_total > 0) & (wide.fine_total > 0)).sum()),
            also_2026=int(((med.sw_2026_total > 0) & (med.fine_2026_total > 0)).sum()),
            paths=selected,
            source=digest(OUT / "comparison.parquet"),
        ),
    )
    print("历史诊断", len(df), df.qualified.sum(), ids, flush=True)
