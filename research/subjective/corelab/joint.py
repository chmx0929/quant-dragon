"""周五观察组的联合压力测试。行业参数和个股参数同改，五个信号星期均保留，不重排赢家。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from . import account
from .census import evidence
from .common import END, OUT, PERIODS, PRIMARY, period, read
from .control import tape
from .grid import cache, init, single_params
from .placebo import assignments
from .pool_stress import DESIGN, choose, events

WINDOW = (15, 20, 25)
CAP = (10150, 10200, 10250)
SECTOR = ["n", "rise", "edge", "spacing"]
STOCK = ["vol", "amount_days", "amount_ratio", "move", "sse_ma", "cap_bp"]
KEYS = [*SECTOR, *STOCK]
WEIGHTED = ["total", "dd", "closed", "wins", "open"]


def inputs(p, bars):
    """临时构建本轮专用 MA 行和 3 个上限字段。仅对本进程新载入的行情有效。"""
    quote = pd.DataFrame(p.amount)
    r1 = pd.DataFrame(p.adj).pct_change(fill_method=None)
    vol = []
    ratios = []
    gate = []
    for i, size in enumerate(WINDOW):
        val = np.round(r1.rolling(size).std().to_numpy(), 12)
        val[~np.isfinite(val)] = np.inf
        vol.append(val)
        ratios.append((quote / quote.rolling(size).mean().shift(1)).to_numpy())
        gate.append(p.sse >= pd.Series(p.sse).rolling(size).mean().to_numpy() - 1e-10)
        cap = np.minimum(p.ceiling, np.floor(p.pre_close * CAP[i] / 100 + 1e-8) / 100)
        filled = p.buy & (p.open < cap - 1e-8)
        use = np.where(filled, p.open / cap, 0.0)
        if i == 1:
            np.testing.assert_array_equal(use, bars[:, :, 9])
            np.testing.assert_array_equal(gate[i], p.gates[1])
        bars[:, :, 8 + i] = use
    p.gates = np.asarray(gate)
    return vol, ratios


def trials(p, src, bars, vol, ratios):
    arch = cache(p, src)
    index = arch[2]
    member = tape(p, src, arch)
    market = (bars, account.segments(index))
    rule = read(OUT / "consistency.json")["paths"]["friday"]["rule"]
    if (
        rule["slots"],
        rule["cool"],
        rule["exit"],
        rule["role"],
        rule["event"],
        rule["age"],
    ) != (3, 1, 0, 3, 0, 3):
        raise ValueError("该路径只适用于原周五短持观察组")
    grid = np.array(list(product(range(3), range(3), range(1, 6))), np.int32)
    params = np.array(
        [single_params(dict(rule, market=ma, limit=cap, day=d)) for ma, cap, d in grid],
        np.int32,
    )
    bounds = {w: period(p.days, *PERIODS[w]) for w in ("long", "review")}
    look, growth, relative, gap = DESIGN[0]
    tables = []
    select = [account.FIELDS.index(name) for name in WEIGHTED]
    possible = (
        p.available
        & (np.abs(p.r5) <= 0.04 + 1e-12)
        & np.logical_or.reduce([r < 0.8 - 1e-12 for r in ratios])
    )
    for n in look:
        seg = events(p, member, index, n, min(growth), min(relative))
        for rise, edge, spacing in product(growth, relative, gap):
            _, roles = choose(seg, index.shape, rise, edge, spacing)
            ticks = assignments(
                roles[:, 2], roles[:, [0, 1, 3]], member, possible, index, 4, 61, 250
            )
            d, j, g = ticks.T
            for iv, days in enumerate(WINDOW):
                order = np.lexsort((g, j, vol[iv][d, j], d))
                rec = ticks[order]
                at, stock = rec[:, :2].T
                returns = np.abs(p.r5[at, stock])
                for ia, size in enumerate(WINDOW):
                    amount = ratios[ia][at, stock]
                    for cut, quiet in product((0.6, 0.7, 0.8), (0.02, 0.03, 0.04)):
                        book = rec[(amount < cut - 1e-12) & (returns <= quiet + 1e-12)]
                        ptr = np.r_[
                            0, np.cumsum(np.bincount(book[:, 0], minlength=len(p.days)))
                        ].astype(np.int32)[None, :]
                        built = (
                            book,
                            ptr,
                            np.arange(len(book), dtype=np.int32)[None, :],
                        )
                        values = np.broadcast_to(
                            [n, rise, edge, spacing, days, size, cut, quiet],
                            (len(grid), 8),
                        )
                        extra = np.c_[
                            np.array(WINDOW)[grid[:, 0]],
                            np.array(CAP)[grid[:, 1]],
                            grid[:, 2],
                        ]
                        results = [
                            account.run(params, p, span, market, index, built)[
                                :, select
                            ]
                            for span in bounds.values()
                        ]
                        tables.append(np.column_stack((values, extra, *results)))
        print(src, n, "联合参数对照", len(tables) * len(grid), flush=True)
    columns = [*KEYS, "day", *[f"{w}_{field}" for w in bounds for field in WEIGHTED]]
    df = pd.DataFrame(np.vstack(tables), columns=columns)
    for k in KEYS + ["day"]:
        if k not in ("amount_ratio", "move"):
            df[k] = df[k].astype(np.int16)
    for w in bounds:
        df[w + "_win"] = 100 * df[w + "_wins"] / df[w + "_closed"].replace(0, np.nan)
    return df


def reconcile(df, src):
    """分别固定行业、固定个股，逐行核对先前各自的压力表。"""
    base = df[df.day == 5]
    locked_stock = (20, 20, 0.7, 0.03, 20, 10200)
    for file, freeze, values, join in [
        ("weekly", SECTOR, (3, 5, 2, 5), STOCK),
        ("event_variants", STOCK, locked_stock, SECTOR),
    ]:
        table = pd.read_csv(OUT / (file + ".csv"))
        if file == "event_variants":
            table = table[table.strategy == "friday"]
        table = table[table.source == src]
        sub = (
            base.loc[(base[freeze] == values).all(axis=1)].set_index(join).sort_index()
        )
        for w in ("long", "review"):
            expected = table[table.period == w].set_index(join).sort_index()
            if not sub.index.equals(expected.index):
                raise ValueError("压力测试参数锚点不一致")
            for key in WEIGHTED:
                np.testing.assert_allclose(
                    sub[w + "_" + key], expected[key], atol=1e-7, rtol=0
                )


def joint(threads=8):
    evidence()
    p, z = init(END, threads)
    vol, ratios = inputs(p, z)
    both = []
    for src in PRIMARY:
        df = trials(p, src, z, vol, ratios)
        reconcile(df, src)
        if len(df) != 59049 * 5 or df.duplicated([*KEYS, "day"]).any():
            raise ValueError("联合网格不完整")
        both.append(df.set_index([*KEYS, "day"]).add_prefix(src + "_"))
    allrows = both[0].join(both[1], validate="one_to_one").reset_index()
    if (
        allrows[
            ["sw_long_total", "fine_long_total", "sw_review_total", "fine_review_total"]
        ]
        .isna()
        .any()
        .any()
    ):
        raise ValueError("行业参数未对齐")
    allrows.to_parquet(OUT / "joint.parquet", index=False, compression="zstd")
    output = []
    for w in ("long", "review"):
        for d, by in allrows.groupby("day"):
            cols = [s + "_" + w + "_" for s in PRIMARY]
            low = by[[s + "total" for s in cols]].min(axis=1)
            low_win = by[[s + "win" for s in cols]].min(axis=1, skipna=False)
            stats = dict(
                period=w,
                day=d,
                count=len(by),
                positive=int((low > 0).sum()),
                positive_and_win55=int(((low > 0) & (low_win >= 55)).sum()),
            )
            for src in PRIMARY:
                series = by[src + "_" + w + "_total"]
                stats[src + "_median"] = series.median()
                stats[src + "_p10"] = series.quantile(0.1)
                stats[src + "_p90"] = series.quantile(0.9)
                stats[src + "_win"] = by[src + "_" + w + "_win"].median()
                stats[src + "_dd"] = by[src + "_" + w + "_dd"].median()
            output.append(stats)
    pd.DataFrame(output).to_csv(
        OUT / "joint_summary.csv", index=False, encoding="utf-8-sig"
    )
