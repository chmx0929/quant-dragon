"""逐年只按当时可见分数选择耐受参数变化的区域，比较独立、滚动和不同形态表决。"""

from time import perf_counter
from itertools import product
import argparse
import gc
import json

import numpy as np
import pandas as pd
from numba import njit, prange
from . import assessment, panel, manual, verify_open, tradepack, recipes, exits, sweep
from .common import ROOT, table, dump, init
from ..settings import require

DIR = ROOT / "landscape"
Q = 128
COORD = ["entry", "market", "cap", "sell"]


def axes(ac):
    # 每个入口先按实际规则表确定变化维度，不假设等长的规则表也有相同顺序。
    names = (
        ["window", "level", "quality", "concept_gate", "ranking"]
        if "window" in ac.rules.columns
        else ["setup", "quality", "concept_gate", "ranking"]
    )
    dims = [name for name in ac.rules if name != "form"]
    template = ac.rules[dims].drop_duplicates()
    require(len(template) == len(ac.rules), "重复的入口坐标")
    result = {}
    for name in names:
        alternatives = [None] * len(template)
        for v in template.groupby(
            [c for c in dims if c != name], sort=False
        ).indices.values():
            for i in v:
                alternatives[i] = v[v != i]
        result[name] = (0, np.stack(alternatives).astype(np.int32))
    for k, count in [("market", len(ac.labels)), ("cap", len(recipes.GAPS))]:
        v = np.arange(count, dtype=np.int32)
        result[k] = (COORD.index(k), np.stack([v[v != i] for i in v]))
    g = exits.grid()
    values = g[exits.AXES].to_numpy(int)
    other = (g.family.to_numpy()[:, None] == g.family.to_numpy()[None, :]) & (
        (values[:, None] != values[None, :]).sum(axis=2) == 1
    )
    picks = np.full((len(g), int(other.sum(axis=1).max())), -1, np.int32)
    for s in range(len(g)):
        q = np.where(other[s])[0]
        picks[s, : len(q)] = q
    result["sell"] = (3, picks)
    return result


def pool(ac, years):
    total = len(ac.series)
    M = len(ac.labels)
    G = len(recipes.GAPS)
    choices = [f"steady{y % 100}" for y in years]
    frame = {obj: np.empty((total, 3)) for obj in choices}
    require((ac.root / "acceptance.json").exists(), "未经过独立复算")
    previous = 0
    for meta in sorted(ac.root.glob("part_*.json")):
        data = json.loads(meta.read_bytes())
        start, end = data["lo"], data["hi"]
        require(previous == start, "训练排名有缺口")
        previous = end
        raw = pd.read_parquet(
            meta.with_suffix(".parquet"),
            columns=choices + [x + "_sell" for x in choices],
            use_threads=False,
        )
        for obj in choices:
            score = raw[obj].to_numpy().reshape(-1, M * G)
            best = score.argmax(axis=1)
            index = np.arange(len(score))
            v = score[index, best]
            sell = raw[obj + "_sell"].to_numpy().reshape(score.shape)[index, best]
            frame[obj][start:end] = np.column_stack([best, sell, v])
    require(previous == total, "训练排名尾部有缺口")
    names = (
        ac.rules.setup if ac.kind in ("rules", "lagged", "liquid") else ac.rules.ranking
    )
    rows = []
    for y, obj in zip(years, choices, strict=True):
        v = frame[obj]
        data = pd.DataFrame(
            dict(
                entry=np.arange(total),
                market=v[:, 0].astype(int) // G,
                cap=v[:, 0].astype(int) % G,
                sell=v[:, 1].astype(int),
                training=v[:, 2],
                setup_class=names,
                year=y,
            )
        )
        data = data[data.training > 0].sort_values(
            ["training", "entry"], ascending=[False, True]
        )
        rows.append(data.groupby("setup_class", sort=False).head(Q))
    return pd.concat(rows, ignore_index=True)


def expansion(points, dims):
    pieces = [points]
    lookup = {}
    start = len(points)
    for name, (col, index) in dims.items():
        options = index[points[:, col]]
        n, m = options.shape
        candidates = np.repeat(points, m, axis=0)
        candidates[:, col] = options.ravel()
        mapped = np.full(n * m, -1, np.int32)
        valid = candidates[:, col] >= 0
        mapped[valid] = np.arange(start, start + int(valid.sum()), dtype=np.int32)
        start += int(valid.sum())
        lookup[name] = mapped.reshape(n, m)
        pieces.append(candidates[valid])
    return np.ascontiguousarray(np.vstack(pieces), dtype=np.int32), lookup


@njit(cache=True, parallel=True)
def evaluate(series, levels, gate, coords, data):
    output = np.empty((len(coords), 14), np.float64)
    for i in prange(len(coords)):
        r, m, g, s = coords[i]
        v = tradepack.next_entries(series[r], levels, gate[m], g)
        score, _ = assessment.evaluate(v, s, data)
        output[i, :] = score
    return output


def collapse(frame, lookup, scores, cols):
    base = np.arange(len(frame))
    origin = scores[base, cols]
    metrics = []
    for name, mapper in lookup.items():
        got = scores[mapper, cols[:, None]]
        y = np.where(mapper < 0, np.nan, np.maximum(got, 0.0))
        require(np.all(np.any(np.isfinite(y), axis=1)), "没有可比较的参数 " + name)
        median = np.nanmedian(y, axis=1)
        frame["axis_" + name] = median
        metrics.append(median)
    lo, mid, hi = np.percentile(metrics, [25, 50, 75], axis=0)
    frame["robust"] = 0.25 * lo + 0.50 * mid + 0.25 * hi
    frame["q25"] = lo
    frame["q50"] = mid
    frame["q75"] = hi
    return origin


def neighbors(ac, z, folder):
    years = range(2023 if z.model else 2022, 2026)
    elite = pool(ac, years)
    keys = elite[COORD].to_numpy(np.int32)
    best = pd.read_csv(ac.root / "best.csv")
    points = pd.concat([elite[COORD], best[COORD]], ignore_index=True).to_numpy(
        np.int32
    )
    dims = axes(ac)
    candidates, lookup = expansion(points, dims)
    # 不同年度及相同参数邻居复用同一条完整账户路径。
    shape = (len(ac.series), len(ac.labels), len(recipes.GAPS), len(ac.sells))
    ids = np.ravel_multi_index(candidates.T, shape)
    uniq, inverse = np.unique(ids, return_inverse=True)
    args = np.ascontiguousarray(
        np.column_stack(np.unravel_index(uniq, shape)), dtype=np.int32
    )
    rows = tradepack.selected_rows(z.b, 0, len(ac.series))
    raw = evaluate(rows, z.b.level, z.gate, args, z.data)
    print(ac.mode, "neighbors", len(keys), len(uniq), len(ids), flush=True)
    require(np.isfinite(raw).all(), "邻域非数值")
    elite_idx = np.asarray(elite.year - 2022, int)
    cols = np.r_[
        elite_idx, np.array([assessment.OBJECTIVES.index(x) for x in best.objective])
    ]
    merged = pd.concat([elite, best], ignore_index=True)
    scores = raw[inverse]
    old = collapse(merged, lookup, scores, cols)
    require(
        np.allclose(old[: len(elite)], elite.training, rtol=1e-12, atol=1e-12)
        and np.allclose(old[len(elite) :], best.metric, rtol=1e-12, atol=1e-12),
        "训练原始分数不匹配",
    )
    elite = merged.iloc[: len(elite)].dropna(axis=1, how="all").copy()
    elite["year"] = elite.year.astype(int)
    elite.sort_values(
        ["year", "robust", "training", *COORD],
        ascending=[True, False, False, True, True, True, True],
        inplace=True,
    )
    elite["family_rank"] = elite.groupby(["year", "setup_class"]).cumcount() + 1
    elite["rank"] = elite.groupby("year").cumcount() + 1
    table(folder / "training.parquet", elite)
    top = elite[elite.family_rank == 1].reset_index(drop=True)
    table(folder / "shortlist.csv", top)
    records = []
    for k, obj in enumerate(best.objective):
        v = len(keys) + k
        for axis, indices in lookup.items():
            active = indices[v]
            active = active[active >= 0]
            out = scores[active]
            s = pd.DataFrame(candidates[active], columns=COORD)
            s["from"] = obj
            s["axis"] = axis
            s["score"] = out[:, cols[v]]
            s["equity"] = out[:, 8]
            s["limited"] = out[:, 9] >= 0
            s["dominant"] = out[:, 10] >= 0
            s["late_pass"] = out[:, 11] >= 0
            records.append(s)
    table(folder / "neighbors.csv", pd.concat(records, ignore_index=True))
    return top, dict(centers=len(elite), unique=len(uniq), comparisons=len(ids))


def ballot(ac, group, need):
    days = ac.a.market.day.to_list()
    choices = {}
    if not len(group):
        return choices
    for i, day in enumerate(days):
        ballots = {}
        for rank, rule in enumerate(group):
            if not ac.gates[rule.market, i]:
                continue
            j = ac.series[rule.entry, i]
            if j < 0:
                continue
            if j not in ballots:
                ballots[j] = [0, -rank]
            ballots[j][0] += 1
        if ballots:
            number, support = max(ballots.values())
            if number >= need:
                choices[day] = group[-support]
    return choices


def schedules(ac, top):
    by = {
        y: [manual.Rule.from_row(w) for w in g.itertuples()]
        for y, g in top.groupby("year")
    }
    for y, plans in by.items():
        if y >= 2024:
            yield "center" + str(y)[2:], plans[0]
    yield "walk_center", {int(y) + 1: v[0] for y, v in by.items()}
    for size, need in product((3, 7, 99), (1, 2)):
        key = f"vote{size}_{need}"
        fixed = ballot(ac, by[2024][:size], need)
        yield key, fixed
        dynamic = {}
        for y, plans in by.items():
            path = fixed if y == 2024 else ballot(ac, plans[:size], need)
            dynamic.update({d: x for d, x in path.items() if int(d[:4]) == y + 1})
        yield "walk_" + key, dynamic


def play(ac, top, ctrl, folder):
    out = []
    tickets = []
    cash = []
    for label, rule in schedules(ac, top):
        h, o = ac.run(rule)
        out.append(
            dict(
                mode=ac.mode,
                pool=ac.scope,
                kind=ac.kind,
                objective=label,
                **verify_open.performance(h, o, ctrl),
            )
        )
        tickets.append(o.assign(objective=label))
        cash.append(h.assign(objective=label))
    stats = pd.DataFrame(out)
    table(folder / "report.csv", stats)
    table(folder / "orders.parquet", pd.concat(tickets, ignore_index=True))
    table(folder / "daily.parquet", pd.concat(cash, ignore_index=True))
    print(
        stats[
            [
                "objective",
                "n",
                "equity",
                "dd",
                "late_n",
                "late_equity",
                "late_dd",
                "pass_statistics",
            ]
        ]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


def check(ac, opt, mode):
    start = perf_counter()
    ac.attach(mode, opt.pool, opt.kind)
    folder = DIR / opt.pool / opt.kind / mode
    b = tradepack.create(ac.a, mode, opt.pool, sweep.query(mode, opt.pool, opt.kind))
    z = assessment.inputs(b, opt.kind in ("model", "learn", "mix"))
    top, qa = neighbors(ac, z, folder)
    play(ac, top, z.control, folder)
    dump(
        folder / "summary.json",
        dict(
            mode=mode,
            kind=opt.kind,
            pool=opt.pool,
            **qa,
            seconds=perf_counter() - start,
        ),
    )
    print("done", mode, round(perf_counter() - start, 2), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--modes", nargs="+", default=["priority"])
    cli.add_argument("--pool", default="all")
    cli.add_argument("--kind", default="rules")
    opt = cli.parse_args()
    init()
    account = manual.Account(panel.assets())
    for mode in opt.modes:
        check(account, opt, mode)
        gc.collect()


if __name__ == "__main__":
    main()
