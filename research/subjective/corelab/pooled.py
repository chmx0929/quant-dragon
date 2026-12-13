"""在两次网格都完成后统一计算仓数、卖法邻域，复核增补行。此步骤只作历史描述。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import account
from .census import evidence
from .common import (
    DICT,
    END,
    OUT,
    PERIODS,
    PRIMARY,
    RULE,
    SLOTS,
    digest,
    period,
    read,
    save,
)
from .grid import cache, compact, init, single_params
from .ranking import YEARS
from .robust import annually, resample, stress
from .verify import one
from .waiting import confirmations
from .waves import TIMEOUT


def combine():
    evidence()
    core = read(OUT / "leaders.json")
    wave = read(OUT / "wave_leader.json")
    lean = [
        *RULE,
        "cross",
        "checks",
        "qualified",
        "floor_win",
        "floor_total",
        "peak_dd",
    ]
    labels = [
        "closed",
        "entry_days",
        "win",
        "dd",
        "total",
        "2026_total",
        "2026_win",
        "short_total",
        "short_win",
    ]
    lean.extend(f"{s}_{k}" for s in PRIMARY for k in labels)
    inputs = [("comparison", core["source"]), ("wave_comparison", wave["grid"])]
    groups = []
    for flag, (file, sha) in enumerate(inputs):
        path = OUT / f"{file}.parquet"
        if digest(path) != sha:
            raise ValueError("基础或扩展组指纹异常")
        d = pd.read_parquet(path, columns=lean)
        d["wave"] = flag
        groups.append(d)
    allrows = pd.concat(groups, ignore_index=True)
    del groups
    cluster = list(RULE[:-2])
    center = allrows.groupby(cluster, sort=False).cross.transform("median")
    sizes = allrows.groupby(cluster, sort=False).cross.transform("size")
    if (
        not set(sizes.unique()) == {42, 120}
        or len(allrows) != core["count"] + wave["count"]
    ):
        raise ValueError("邻域缺少已测参数")
    allrows["pooled_median"] = center
    allrows["pooled_score"] = 0.7 * allrows.cross + 0.3 * center
    good = (
        allrows[allrows.qualified]
        .copy()
        .sort_values(
            ["pooled_score", "wave", *RULE],
            ascending=[False] + [True] * (1 + len(RULE)),
        )
    )
    good.insert(0, "place", np.arange(len(good)) + 1)
    good["exit_label"] = [
        (f"下一轮或{TIMEOUT[x.exit]}日" if x.exit != 17 else "只等下一轮")
        if x.wave
        else DICT["exit"][x.exit]
        for x in good.itertuples()
    ]
    wide = allrows[
        (allrows.sw_closed >= 150)
        & (allrows.fine_closed >= 150)
        & (allrows.sw_entry_days >= 75)
        & (allrows.fine_entry_days >= 75)
    ]
    info = dict(
        count=len(allrows),
        qualified=len(good),
        enough=len(wide),
        both_positive=int((wide.floor_total > 0).sum()),
        also_2026=int(((good.sw_2026_total > 0) & (good.fine_2026_total > 0)).sum()),
        highest_return=allrows.loc[
            allrows.sw_total.idxmax(), ["wave", *RULE, "sw_total", "fine_total"]
        ].to_dict(),
        highest_win=wide.loc[
            wide.floor_win.idxmax(), ["wave", *RULE, "sw_win", "fine_win"]
        ].to_dict(),
        highest_score=good.iloc[0][["wave", *RULE, "pooled_score"]].to_dict(),
    )
    del wide, allrows, center, sizes
    yearkeys = [f"{y}_{k}" for y in YEARS for k in ("total", "wins", "closed")]
    keys = ["wave", *RULE]
    for src in PRIMARY:
        parts = []
        for flag, name in enumerate(("history", "waves")):
            query = good.loc[good.wave == flag, list(RULE)]
            for path in sorted(OUT.glob(f"{name}_*_{src}_?.parquet")):
                frame = pd.read_parquet(path, columns=[*RULE, *yearkeys])
                sub = frame.merge(query, on=list(RULE), validate="one_to_one")
                sub["wave"] = flag
                parts.append(sub)
        a = pd.concat(parts, ignore_index=True)
        for y in YEARS:
            a[f"{y}_win"] = 100 * a[f"{y}_wins"] / a[f"{y}_closed"]
        good = good.merge(
            a.set_index(keys).add_prefix(src + "_").reset_index(),
            on=keys,
            how="left",
            validate="one_to_one",
            suffixes=("", "_reset"),
        )
    for k in ("total", "win", "closed"):
        cols = [f"{s}_{y}_{k}" for s in PRIMARY for y in YEARS]
        if good[cols].isna().any().any():
            raise ValueError("年度结果缺失")
        good["min_" + k] = good[cols].min(axis=1)
    pos = good[good.min_total > 0]
    stable = pos[pos.min_win >= 50]
    info.update(
        positive_years=len(pos),
        win50=len(stable),
        win55=int((pos.min_win >= 55).sum()),
        stable_best=stable.iloc[0][["wave", *RULE, "place"]].to_dict(),
    )
    good.to_csv(OUT / "pooled.csv", index=False, encoding="utf-8-sig")
    save(OUT / "pooled.json", info)
    print("合计", len(good), "行历史达标", info["highest_score"], flush=True)


def changes(p, z, arch, flags, rule):
    for k in RULE:
        choices = (
            TIMEOUT if k == "exit" else (SLOTS if k == "slots" else range(len(DICT[k])))
        )
        for v in choices:
            setting = dict(rule, **{k: v})
            book = compact(p, arch[0], arch[2], setting)
            if k == "exit":
                label = f"下一轮或{TIMEOUT[v]}日" if v != 17 else "只等下一轮"
            else:
                label = DICT[k][v] if DICT[k] else str(v)
            for w in ("long", "review", "short"):
                a, _, _ = account.run(
                    single_params(setting),
                    p,
                    period(p.days, *PERIODS[w]),
                    (z, account.segments(arch[2])),
                    arch[2],
                    book,
                    True,
                    wave=flags[setting["event"]],
                )
                yield dict(
                    dimension=k,
                    value=v,
                    label=label,
                    default=v == rule[k],
                    period=w,
                    **dict(zip(account.FIELDS, a, strict=True)),
                    win=100 * a[4] / a[3] if a[3] else None,
                )


def pooled(threads=8):
    combine()
    p, z = init(END, threads)
    rule = read(OUT / "wave_leader.json")["rule"]
    tbl = {k: [] for k in ("stress", "bootstrap", "years", "neighbors")}
    for src in PRIMARY:
        arch = cache(p, src)
        flags = confirmations(p, arch[2])
        wave = flags[rule["event"]]
        book = compact(p, arch[0], arch[2], rule)
        tbl["neighbors"].extend(
            dict(source=src, strategy="wave", **row)
            for row in changes(p, z, arch, flags, rule)
        )
        for w in ("long", "review"):
            _, ticks, detail = one(rule, p, z, arch, w, book=book, wave=wave)
            tag = dict(source=src, strategy="wave", period=w)
            tbl["stress"].extend(
                {**tag, **r} for r in stress(p, arch[2], book[0], rule, w, detail, wave)
            )
            tbl["bootstrap"].append({**tag, **resample(ticks, detail)})
            if w == "long":
                tbl["years"].extend({**tag, **r} for r in annually(p, ticks, detail))
    for k, rows in tbl.items():
        pd.DataFrame(rows).to_csv(
            OUT / f"wave_{k}.csv", index=False, encoding="utf-8-sig"
        )
