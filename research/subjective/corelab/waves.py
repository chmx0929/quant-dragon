"""事后增补，专门研究等下一轮。保持原有选股和成交约束，用同一组年度门槛，绝不改写冻结方案。"""

from __future__ import annotations

from itertools import product
from time import perf_counter

import numpy as np
import pandas as pd

from . import account, features
from .census import HISTORY, SHORT_COLS, evidence
from .common import (
    END,
    OUT,
    PERIODS,
    PRIMARY,
    RULE,
    describe,
    digest,
    period,
    read,
    save,
)
from .grid import cache, coarse, compact, frame, init, refine
from .ranking import CONCISE, GATE_KEYS, variants
from .verify import one
from .waiting import confirmations

TIMEOUT = {3: 10, 4: 20, 5: 60, 11: 120, 12: 250, 17: 0}


def new_params(stage, design):
    """只替换退出维度。已经在基础网格的下单方式不再重复。"""
    a = design[design[:, -1] == 0, :-1]
    if stage == "refine":
        a = a[~((a[:, 5:8] == 0).all(axis=1) & np.isin(a[:, 8], [1, 3, 10]))]
    out = np.repeat(a, len(TIMEOUT), axis=0)
    return np.column_stack((out, np.tile(np.array(list(TIMEOUT), np.int32), len(a))))


def waves(threads=8):
    evidence()
    shortlist = pd.read_csv(OUT / "shortlist.csv")
    p, z = init(END, threads)
    manifest = {}
    for src in PRIMARY:
        arch = cache(p, src)
        rows, _, index, _ = arch
        market = z, account.segments(index)
        flags = confirmations(p, index)
        for ev in range(4):
            t = perf_counter()
            built = features.books(p, rows, index, ev)
            for stage, base in [
                ("grid", coarse(ev)),
                ("refine", refine(shortlist, ev)),
            ]:
                prm = new_params(stage, base)
                if len(prm) == 0:
                    continue
                extra = {}
                for key, span in HISTORY.items():
                    raw = account.run(
                        prm,
                        p,
                        period(p.days, *span),
                        market,
                        index,
                        built,
                        wave=flags[ev],
                    )
                    if key == "long":
                        table = frame(ev, prm, raw)
                    else:
                        for name in SHORT_COLS:
                            col = raw[:, account.FIELDS.index(name)]
                            extra[f"{key}_{name}"] = (
                                col.astype(np.int32)
                                if name
                                in ("closed", "wins", "entry_days", "open", "writeoffs")
                                else col.copy()
                            )
                path = OUT / f"waves_{stage}_{src}_{ev}.parquet"
                table = pd.concat([table, pd.DataFrame(extra)], axis=1)
                table.insert(
                    len(RULE), "wave_timeout", table.exit.map(TIMEOUT).astype(np.int16)
                )
                table.to_parquet(path, index=False, compression="zstd")
                manifest[path.name] = dict(count=len(prm), sha256=digest(path))
                print(
                    src, ev, stage, len(prm), round(perf_counter() - t, 2), flush=True
                )
            del built
        del arch, index, rows, flags, market
    save(
        OUT / "wave_files.json",
        dict(files=manifest, required=read(OUT / "review.json")["frozen"]),
    )


def combine(stage, ev, manifest):
    by = []
    good = []
    metrics = []
    a = None
    for src in PRIMARY:
        path = OUT / f"waves_{stage}_{src}_{ev}.parquet"
        if digest(path) != manifest[path.name]["sha256"]:
            raise ValueError("等待策略明细指纹不符")
        x, raw, passed = variants(path)
        keys = [*RULE, "wave_timeout"]
        if a is None:
            a = x[keys].copy()
            a["stage"] = int(stage == "refine")
        elif not a[keys].equals(x[keys]):
            raise ValueError("等待策略组合错位")
        good.append(passed)
        by.append(raw)
        metrics.append(x[[*CONCISE, "all_win"]].copy().add_prefix(src + "_"))
        del x
    a["checks"] = good[0] + good[1]
    a["qualified"] = a.checks == len(GATE_KEYS) * 2
    a["cross"] = 0.7 * np.minimum(*by) + 0.3 * np.maximum(*by)
    return pd.concat([a, *metrics], axis=1)


def select_wave():
    evidence()
    data = read(OUT / "wave_files.json")
    if data["required"] != digest(OUT / "frozen.json"):
        raise ValueError("原研究身份不符")
    df = pd.concat(
        [
            combine(s, e, data["files"])
            for e, s in product(range(4), ("grid", "refine"))
        ],
        ignore_index=True,
    )
    if df.duplicated(list(RULE)).any() or len(df) != 1242432:
        raise ValueError("等待策略参数重复或缺行")
    df["floor_win"] = np.minimum(df.sw_win, df.fine_win)
    df["floor_total"] = np.minimum(df.sw_total, df.fine_total)
    df["peak_dd"] = np.maximum(df.sw_dd, df.fine_dd)
    df["neighbors"] = df.groupby(list(RULE[:-2]), sort=False).cross.transform("median")
    df["history_score"] = 0.7 * df.cross + 0.3 * df.neighbors
    df.to_parquet(OUT / "wave_comparison.parquet", index=False, compression="zstd")
    order = ["checks", "history_score", *RULE]
    pick = df.sort_values(order, ascending=[False, False] + [True] * len(RULE))
    pick.iloc[:200].to_csv(OUT / "wave_top.csv", index=False, encoding="utf-8-sig")
    both = (df.sw_closed >= 75) & (df.fine_closed >= 75)
    stats = []
    for deadline, subset in df.groupby("wave_timeout"):
        liquid = subset.loc[both[subset.index]]
        row = dict(
            timeout=deadline,
            count=len(subset),
            qualified=int(subset.qualified.sum()),
            active=len(liquid),
        )
        for key in (
            "sw_total",
            "fine_total",
            "sw_win",
            "fine_win",
            "sw_dd",
            "fine_dd",
            "sw_2026_total",
            "fine_2026_total",
        ):
            row[key] = liquid[key].median()
        stats.append(row)
    pd.DataFrame(stats).to_csv(
        OUT / "wave_counts.csv", index=False, encoding="utf-8-sig"
    )
    row = pick.iloc[0]
    rule = {k: int(row[k]) for k in RULE}
    desc = describe(rule)
    desc["exit"] = (
        "只等下一轮"
        if not TIMEOUT[rule["exit"]]
        else f"下一轮或{TIMEOUT[rule['exit']]}日"
    )
    save(
        OUT / "wave_leader.json",
        dict(
            rule=rule,
            description=desc,
            count=len(df),
            passed=int(df.qualified.sum()),
            max_checks=int(row.checks),
            grid=digest(OUT / "wave_comparison.parquet"),
        ),
    )
    return rule, row


def wave_check(threads=8):
    rule, winner = select_wave()
    p, z = init(END, threads)
    output = []
    checks = []
    for src in PRIMARY:
        arch = cache(p, src)
        market = z, account.segments(arch[2])
        flags = confirmations(p, arch[2])
        book = compact(p, arch[0], arch[2], rule)
        for when in PERIODS:
            folder = OUT / "descriptive" / "wave" / src / when
            row, _, _ = one(
                rule, p, z, arch, when, folder, market, book, wave=flags[rule["event"]]
            )
            row["wave_timeout"] = TIMEOUT[rule["exit"]]
            output.append(dict(source=src, strategy="wave", period=when, **row))
            for name in ("total", "win", "closed"):
                if when in ("long", "short", "review"):
                    prefix = {"long": "", "short": "short_", "review": "2026_"}[when]
                    np.testing.assert_allclose(
                        row[name], winner[src + "_" + prefix + name], atol=1e-8, rtol=0
                    )
        for stage, ev in product(("grid", "refine"), range(4)):
            path = OUT / f"waves_{stage}_{src}_{ev}.parquet"
            df = pd.read_parquet(path)
            for n, mode in enumerate(TIMEOUT):
                base = df.iloc[(len(df) // 12) * n * 2 + n if len(df) > 12 else n]
                if base.exit != mode:
                    base = df[df.exit == mode].iloc[n]
                opt = {k: int(base[k]) for k in RULE}
                rec, _, _ = one(
                    opt, p, z, arch, "long", market=market, compare=base, wave=flags[ev]
                )
                checks.append(dict(source=src, stage=stage, event_group=ev, **rec))
        print(src, "增补回放与抽查通过", flush=True)
    for file, rows in [("wave_stats", output), ("wave_check", checks)]:
        pd.DataFrame(rows).to_csv(
            OUT / f"{file}.csv", index=False, encoding="utf-8-sig"
        )
