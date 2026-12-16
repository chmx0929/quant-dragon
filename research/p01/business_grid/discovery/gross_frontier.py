"""还原每个三项达标坐标，合并相同成交路径并检查相邻参数。"""

import argparse
import json
import gc
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    gross_verify as verify,
    gross,
    gross_sweep as gs,
    manual,
    panel,
    tradepack,
    assessment,
    landscape,
    recipes,
)
from .common import init, table, dump, digest
from ..settings import require

COORD = ["entry", "market", "cap", "sell"]
FLAGS = [
    "n",
    "w",
    "win",
    "equity",
    "dd",
    "late_n",
    "late_w",
    "late_win",
    "late_equity",
    "late_dd",
    "2025_equity",
    "2026_equity",
    "beats",
    "both",
    "annual",
    "hash1",
    "hash2",
]


@njit(cache=True)
def result(nexts, sell, data):
    ids, sale, curves, marks, cuts, when, lookup, rest, ref, model = data
    e = nexts[0]
    n = w = recent = w2 = 0
    nav = peak = top = after = year0 = year1 = 1.0
    draw = late = 0.0
    h = 3431
    g = 816553
    for y in range(5):
        d = cuts[y] if y < 4 else len(nexts) - 1
        while e >= 0:
            k = ids[e, sell]
            out = sale[k]
            if out > d:
                break
            c = curves[k]
            # 同一分组中事件行号唯一确定股票、信号日期和概念，卖出日另编码。
            h = (h * 1000003 + e * 2003 + out) % 2147483647
            g = (g * 7723 + e * 3301 + out) % 1000000007
            if out > cuts[2]:
                v = rest[lookup[k]] if when[e] < cuts[2] else c
                late = max(late, v[3], 1 - after * v[1] / top)
                top = max(top, after * v[2])
                after *= v[0]
                if out < len(nexts) - 1:
                    recent += 1
                    w2 += int(c[0] > 1 + 1e-12)
            draw = max(draw, c[3], 1 - nav * c[1] / peak)
            peak = max(peak, nav * c[2])
            nav *= c[0]
            if out < len(nexts) - 1:
                n += 1
                w += int(c[0] > 1 + 1e-12)
            e = nexts[out] if nav > 0 else -1
        value = nav
        if e >= 0 and when[e] < d:
            value *= marks[e, 0]
        if y == 2:
            year0 = value
        if y == 3:
            year1 = value
    rate = w / max(1, n)
    rate2 = w2 / max(1, recent)
    y25 = year1 / year0 if year0 > 0 else 1.0
    y26 = nav / year1 if year1 > 0 else 1.0
    beats = nav > ref[0] + 1e-10 and draw <= ref[1] + 1e-12 and rate >= ref[2] - 1e-12
    both = (
        beats
        and after > ref[3] + 1e-10
        and late <= ref[4] + 1e-12
        and rate2 >= ref[5] - 1e-12
    )
    annual = both and y25 > ref[6] + 1.0e-10 and y26 > ref[7] + 1.0e-10
    return np.array(
        [
            float(n),
            float(w),
            rate,
            nav,
            draw,
            float(recent),
            float(w2),
            rate2,
            after,
            late,
            y25,
            y26,
            1.0 if beats else 0.0,
            1.0 if both else 0.0,
            1.0 if annual else 0.0,
            float(h),
            float(g),
        ],
        np.float64,
    )


@njit(cache=True, parallel=True)
def recover(series, level, gates, ptr, coordinates, data):
    found = np.empty(ptr[-1], np.int32)
    for i in prange(len(coordinates)):
        r, m, c = coordinates[i]
        future = tradepack.next_entries(series[r], level, gates[m], c)
        start = ptr[i]
        for sell in range(data[0].shape[1]):
            if gs.assess(future, sell, data)[0][10] >= 0:
                if start < ptr[i + 1]:
                    found[start] = sell
                start += 1
        if start != ptr[i + 1]:
            found[ptr[i]] = -1
    return found


@njit(cache=True, parallel=True)
def all_results(series, level, gates, coordinates, data):
    out = np.empty((len(coordinates), 17), np.float64)
    for i in prange(len(coordinates)):
        r, m, c, s = coordinates[i]
        future = tradepack.next_entries(series[r], level, gates[m], c)
        out[i] = result(future, s, data)
    return out


def variables(z):
    b = z.b
    return (tradepack.selected_rows(b, 0, len(b.selected)), b.level, z.gate)


def frame(matrix, params, data):
    x = np.ascontiguousarray(matrix, dtype=np.int32)
    v = all_results(*params, x, data)
    q = pd.concat(
        [pd.DataFrame(x, columns=COORD), pd.DataFrame(v, columns=FLAGS)], axis=1
    )
    for key in [
        "n",
        "w",
        "late_n",
        "late_w",
        "hash1",
        "hash2",
        "beats",
        "both",
        "annual",
    ]:
        q[key] = q[key].astype("int64")
    return q


def fronts(z, folder, params):
    status = json.loads((folder / "status.json").read_bytes())
    files = sorted(folder.glob("part_*.parquet"))
    count = []
    index = []
    total = 0
    for file in files:
        n = pd.read_parquet(file, columns=["n_dominant"]).n_dominant.to_numpy(int)
        keep = np.flatnonzero(n)
        if len(keep):
            count.append(n[keep])
            index.append(keep + total)
        total += len(n)
    require(total * len(z.b.grid) == status["total"], "分片行数变化")
    if not count:
        require(status["counts"]["dominant"] == 0, "达标非零")
        return pd.DataFrame(columns=[*COORD, *FLAGS, "frontier", "unique"])
    count = np.concatenate(count)
    pos = np.concatenate(index)
    M, G = len(z.cal), len(recipes.GAPS)
    axes = np.column_stack([pos // (M * G), pos // G % M, pos % G]).astype(np.int32)
    ptr = np.r_[0, count.cumsum()]
    found = recover(*params, ptr, axes, z.data)
    require((found >= 0).all(), "达标统计与 CPU 不一致")
    full = frame(
        np.column_stack((np.repeat(axes, count, axis=0), found)), params, z.data
    )
    require(full.beats.eq(1).all(), "还原后存在未达标")
    totals = status["counts"]
    require(
        len(full) == totals["dominant"]
        and full.both.sum() == totals["both"]
        and full.annual.sum() == totals["annual"],
        "多目标计数与全枚举不同",
    )
    full = full.sort_values(
        ["equity", "win", "dd", *COORD],
        ascending=[False, False, True, True, True, True, True],
    ).reset_index(drop=True)
    full["unique"] = ~full.duplicated(["hash1", "hash2"])
    full["frontier"] = False
    # 仅一条路径计入多目标前沿，相同表现保留最先出现的一条。
    kept = []
    for row in full[full.unique].itertuples():
        if not any(w >= row.win and d <= row.dd for w, d in kept):
            kept.append((row.win, row.dd))
            full.at[row.Index, "frontier"] = True
    return full


def perturbation(ac, z, folder, params, candidates):
    dim = landscape.axes(ac)
    pts = candidates[COORD].to_numpy(np.int32)
    result, lookup = landscape.expansion(pts, dim)
    matrix = frame(result, params, z.data)
    require(
        np.allclose(
            matrix.iloc[: len(pts)][["equity", "win", "dd"]].to_numpy(),
            candidates[["equity", "win", "dd"]].to_numpy(),
            atol=1e-10,
            rtol=1e-10,
        ),
        "原坐标复算失败",
    )
    rows = []
    values = []
    for i, row in candidates.reset_index(drop=True).iterrows():
        for axis, index in lookup.items():
            take = index[i]
            alt = matrix.iloc[take[take >= 0]].copy()
            alt["objective"] = row.objective
            alt["axis"] = axis
            values.append(alt)
        q = pd.concat(values[-len(lookup) :], ignore_index=True)
        # 保留同一成交序列的参数及其数量，同时核对剔除相同序列后仍有的证据。
        other = q[
            (q.hash1 != matrix.loc[i, "hash1"]) | (q.hash2 != matrix.loc[i, "hash2"])
        ].drop_duplicates(["hash1", "hash2"])
        rows.append(
            dict(
                objective=row.objective,
                n_params=len(q),
                triple=int(q.beats.sum()),
                dual=int(q.both.sum()),
                distinct=len(other),
                distinct_triple=int(other.beats.sum()),
                distinct_dual=int(other.both.sum()),
                median_win=q.win.median(),
                median_equity=q.equity.median(),
                median_dd=q.dd.median(),
            )
        )
    table(folder / "neighbors.parquet", pd.concat(values, ignore_index=True))
    table(folder / "neighbors.csv", pd.DataFrame(rows))


def run(ac, mode, scope, kind):
    path = gs.location(mode, scope, kind)
    chosen = verify.read(mode, scope, kind)
    source = gs.entries(mode, scope, kind)
    ac.attach(mode, scope, kind, source)
    tape = tradepack.create(ac.a, mode, scope, source)
    z = assessment.inputs(tape, kind in ("mix", "learn"))
    require(z.control.vector.shape == (8,), "对照维数不符")
    params = variables(z)
    leaders = fronts(z, path, params)
    table(path / "dominant.parquet", leaders)
    more = []
    h = []
    o = []
    if len(leaders):
        candidates = leaders[leaders.unique & (leaders.frontier | leaders.both.eq(1))]
        for r in candidates.itertuples():
            rule = manual.Rule.from_row(r)
            history, orders = gross.exact(ac, rule)
            stats = gross.split(history, orders)
            for k in FLAGS[:12]:
                require(
                    abs(stats[k] - leaders.at[r.Index, k]) < 1e-8,
                    "入围者成交路径不同 " + str(rule) + " " + k,
                )
            key = f"p{r.Index:05d}"
            more.append(
                dict(
                    objective=key,
                    frontier=r.frontier,
                    annual=r.annual,
                    both=r.both,
                    **verify.archived(ac, rule),
                    **stats,
                )
            )
            h.append(history.assign(objective=key))
            o.append(orders.assign(objective=key))
        table(path / "finalists.csv", pd.DataFrame(more))
        table(path / "paths.parquet", pd.concat(h, ignore_index=True))
        table(path / "fills.parquet", pd.concat(o, ignore_index=True))
    alt = chosen[chosen.entry.notna()].copy()
    if more:
        alt = pd.concat([alt, pd.DataFrame(more)], ignore_index=True)
    perturbation(ac, z, path, params, alt)
    doc = dict(
        kind=kind,
        mode=mode,
        total=len(leaders),
        different=int(leaders.unique.sum()),
        frontier=int(leaders.frontier.sum()),
        both=int(leaders.both.sum()),
        dual_unique=int((leaders.unique & leaders.both.eq(1)).sum()),
        annual=int(leaders.annual.sum()),
        checked=len(more),
        sha256=digest(path / "dominant.parquet"),
    )
    dump(path / "pareto.json", doc)
    print(doc, flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--pool", default="all")
    cli.add_argument("--kind", default="lagged")
    cli.add_argument(
        "--modes", nargs="+", default=["priority", "agree", "clear", "backed"]
    )
    opt = cli.parse_args()
    init()
    a = panel.assets()
    ac = manual.Account(a)
    with gs.activate():
        for mode in opt.modes:
            run(ac, mode, opt.pool, opt.kind)
            gc.collect()


if __name__ == "__main__":
    main()
