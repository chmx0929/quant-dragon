"""事后年度稳定性筛查。条件使用了全部年份，不能据此重新宣告复核成功。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import account
from .census import evidence
from .common import END, OUT, PERIODS, PRIMARY, RULE, describe, save
from .grid import cache, compact, init
from .ranking import YEARS
from .robust import annually, resample, stress, variations
from .verify import one


def candidates():
    approved = pd.read_parquet(
        OUT / "comparison.parquet", filters=[[("qualified", "=", True)]]
    )
    tables = []
    for src in PRIMARY:
        parts = []
        for path in sorted(OUT.glob(f"history_*_{src}_?.parquet")):
            a = pd.read_parquet(
                path,
                columns=[
                    *RULE,
                    *[
                        f"{y}_{k}"
                        for y in YEARS
                        for k in ("wins", "total", "dd", "closed")
                    ],
                ],
            )
            sub = a.merge(approved[list(RULE)], on=list(RULE))
            parts.append(sub)
        a = pd.concat(parts).reset_index(drop=True)
        for y in YEARS:
            a[f"{y}_win"] = 100 * a[f"{y}_wins"] / a[f"{y}_closed"]
        tables.append(a.set_index(list(RULE)).add_prefix(src + "_"))
    allrows = (
        tables[0]
        .join(tables[1])
        .reset_index()
        .merge(approved, on=list(RULE), suffixes=("_reset", ""))
    )
    if len(approved) != len(allrows):
        raise ValueError("年度筛查行数不符")
    for k in ["win", "total", "closed"]:
        cols = [f"{src}_{y}_{k}" for y in YEARS for src in PRIMARY]
        allrows[f"min_{k}"] = allrows[cols].min(axis=1)
    sel = pd.read_csv(OUT / "selection.csv")
    sel["place"] = np.arange(len(sel)) + 1
    allrows = allrows.merge(
        sel[[*RULE, "pass_both", "place"]], on=list(RULE), how="left"
    )
    allrows = allrows.sort_values(
        ["history_score", *RULE], ascending=[False] + [True] * len(RULE)
    )
    allrows.to_csv(OUT / "annual_candidates.csv", index=False, encoding="utf-8-sig")
    positive = allrows.loc[allrows.min_total > 0]
    subset = positive.loc[positive.min_win >= 50]
    prior = subset.loc[subset.pass_both.eq(True)]
    if subset.empty or prior.empty:
        raise ValueError("此分析针对本次历史样本，不可自动调低条件")
    unique = prior.sort_values("place")
    stats = dict(
        qualified=len(approved),
        positive=len(positive),
        above50=len(subset),
        above55=int((positive.min_win >= 55).sum()),
        also_selected=len(prior),
    )
    parameters = {}
    for k, x in [("annual", subset.iloc[0]), ("friday", unique.iloc[0])]:
        rule = {u: int(x[u]) for u in RULE}
        parameters[k] = dict(
            rule=rule,
            desc=describe(rule),
            place=int(x.place) if np.isfinite(x.place) else None,
            min_total=x.min_total,
            min_win=x.min_win,
            min_closed=int(x.min_closed),
        )
    records = dict(summary=stats, paths=parameters)
    save(OUT / "consistency.json", records)
    return parameters


def stability(threads=8):
    evidence()
    paths = candidates()
    p, z = init(END, threads)
    tables = {k: [] for k in ("stats", "stress", "years", "neighbors", "bootstrap")}
    for src in (*PRIMARY, "ths"):
        archive = cache(p, src)
        market = z, account.segments(archive[2])
        for label, v in paths.items():
            rule = v["rule"]
            built = compact(p, archive[0], archive[2], rule)
            if src in PRIMARY:
                tables["neighbors"].extend(
                    dict(source=src, strategy=label, **x)
                    for x in variations(rule, p, z, archive, built, market)
                )
            for w in PERIODS if src in PRIMARY else ("short",):
                folder = OUT / "descriptive" / label / src / w
                summary, ticks, tr = one(rule, p, z, archive, w, folder, market, built)
                key = dict(source=src, strategy=label, period=w)
                tables["stats"].append({**key, **summary})
                if w in ("long", "review"):
                    tables["stress"].extend(
                        {**key, **x}
                        for x in stress(p, archive[2], built[0], rule, w, tr)
                    )
                    tables["bootstrap"].append({**key, **resample(ticks, tr)})
                if w == "long":
                    tables["years"].extend({**key, **x} for x in annually(p, ticks, tr))
                print(src, label, w, round(summary["total"], 2), flush=True)
    for name, v in tables.items():
        pd.DataFrame(v).to_csv(
            OUT / f"consistent_{name}.csv", index=False, encoding="utf-8-sig"
        )
