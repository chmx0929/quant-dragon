"""只读训练期，比较最优坐标、相邻规则稳定区域和多形态一致信号。"""

import argparse
import gc
import json
from dataclasses import asdict
from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange

from ..settings import require
from . import (
    gross,
    gross_verify,
    gross_sweep as gs,
    gross_frontier as gf,
    landscape,
    panel,
    reference,
    tradepack,
    assessment,
    manual,
    recipes,
)
from .common import init, dump, table, digest

K = 48


@njit(cache=True, parallel=True)
def prefixes(series, levels, gate, points, data, year):
    ids, sale, curves, marks, cuts, when, lookup, rest, ref, first = data
    cutoff = cuts[year]
    out = np.empty((len(points), 5), np.float64)
    for i in prange(len(points)):
        entry, m, c, s = points[i]
        future = tradepack.next_entries(
            series[entry, :cutoff], levels, gate[m, :cutoff], c
        )
        cash = peak = 1.0
        dd = 0.0
        n = w = before = 0
        few = 10**6
        e = future[0]
        for y in range(year + 1):
            day = cuts[y]
            while e >= 0 and when[e] < day:
                k = ids[e, s]
                d = sale[k]
                if d > day:
                    break
                a = curves[k]
                dd = max(dd, a[3], 1 - cash * a[1] / peak)
                peak = max(peak, cash * a[2])
                cash *= a[0]
                w += int(a[0] > 1.0 + 1e-12)
                n += 1
                e = future[d] if cash > 0 and d < cutoff else -1
            if y >= first:
                few = min(few, n - before)
            before = n
        if e >= 0 and when[e] < cutoff:
            p = marks[e]
            dd = max(dd, p[3], 1 - cash * p[1] / peak)
            cash *= p[0]
        out[i, 0] = cash
        out[i, 1] = dd
        out[i, 2] = w / max(1, n)
        out[i, 3] = n
        out[i, 4] = (
            1.0
            if n >= 12 * (year + 1 - first)
            and few >= 4
            and 5 * w >= 3 * n
            and dd <= 0.20 + 1.0e-12
            else 0.0
        )
    return out


def shortlist(ac, z, path, year):
    label = "pick" + str(22 + year)
    M, G = len(z.cal), len(recipes.GAPS)
    frames = []
    for meta in sorted(path.glob("part_*.json")):
        cfg = json.loads(meta.read_bytes())
        file = meta.with_suffix(".parquet")
        data = pd.read_parquet(
            file, columns=[label, label + "_sell"], use_threads=False
        )
        score = data[label].to_numpy().reshape(-1, M * G)
        best = score.argmax(axis=1)
        keep = np.arange(len(best))[score.max(axis=1) > 0]
        code = keep * (M * G) + best[keep]
        entry = keep + cfg["lo"]
        frames.append(
            pd.DataFrame(
                dict(
                    entry=entry,
                    market=best[keep] // G,
                    cap=best[keep] % G,
                    sell=data[label + "_sell"].to_numpy()[code],
                    train_gain=data[label].to_numpy()[code],
                    form=ac.rules.setup.to_numpy()[entry],
                )
            )
        )
    all0 = pd.concat(frames, ignore_index=True)
    if len(all0) == 0:
        return all0
    ranked = all0.sort_values(
        ["train_gain", *gf.COORD], ascending=[False, True, True, True, True]
    )
    top = ranked.groupby("form", sort=False).head(K).reset_index(drop=True)
    leader = pd.read_csv(path / "best.csv")
    check = leader[leader.objective.eq(label)].iloc[0]
    require(
        np.array_equal(
            top.loc[0, gf.COORD].to_numpy(int), check[gf.COORD].to_numpy(int)
        ),
        "训练冠军排序不同",
    )
    return top


def stable(z, inputs, dims, points, year):
    matrix, axis = landscape.expansion(points[gf.COORD].to_numpy(np.int32), dims)
    values = prefixes(*inputs, matrix, z.data, year)
    n = len(points)
    require(
        np.allclose(
            values[:n, 0], points.train_gain.to_numpy(), rtol=1.0e-10, atol=1.0e-10
        )
        and np.all(values[:n, 4] == 1),
        "前缀截断复算不符",
    )
    points = points.copy()
    points["train_dd"] = values[:n, 1]
    points["train_win"] = values[:n, 2]
    points["train_n"] = values[:n, 3].astype(int)
    good = []
    med = []
    for axis_name, index in axis.items():
        if not index.size:
            continue
        use = index >= 0
        valid = use.sum(axis=1) > 0
        hit = use & (values[index, 4] > 0) & (values[index, 0] > 1.0)
        rate = np.full(n, np.nan)
        median = np.full(n, np.nan)
        rate[valid] = hit[valid].sum(axis=1) / use[valid].sum(axis=1)
        median[valid] = np.nanmedian(
            np.where(use[valid], values[index[valid], 0], np.nan), axis=1
        )
        points["pass_" + axis_name] = rate
        points["median_" + axis_name] = median
        good.append(rate)
        med.append(median)
    points["stability"] = np.nanmean(good, axis=0)
    points["center"] = np.nanmedian(med, axis=0)
    return points.sort_values(
        ["stability", "center", "train_gain", *gf.COORD],
        ascending=[False] * 3 + [True] * 4,
    ).reset_index(drop=True)


def rank_years(ac, scope, kind, mode, path):
    b = tradepack.create(ac.a, mode, scope, gs.entries(mode, scope, kind))
    z = assessment.inputs(b, kind in ("mix", "learn"))
    inputs = gf.variables(z)
    dims = landscape.axes(ac)
    if "window" not in ac.rules.columns:
        dims.pop("setup", None)
        cfg = ac.rules
        groups = cfg.groupby(
            [x for x in cfg.columns if x != "ranking"], sort=False
        ).indices
        choices = [None] * len(cfg)
        for g in groups.values():
            for i in g:
                choices[i] = g[g != i]
        dims["ranking"] = (0, np.stack(choices).astype(np.int32))
    outputs = []
    for year in range(int(z.model), 4):
        pts = shortlist(ac, z, path, year)
        if not len(pts):
            continue
        q = stable(z, inputs, dims, pts, year)
        q["year"] = 2022 + year
        q["rank"] = np.arange(len(q))
        q["overlap"] = q.duplicated("form")
        outputs.append(q)
        print(
            mode, 2022 + year, len(q), q.form[0], round(q.stability[0], 4), flush=True
        )
    return pd.concat(outputs, ignore_index=True)


def begin_on(a, year):
    return int(np.searchsorted(np.array(a.p.days), str(year) + "0101")) - 1


def apply_models(ac, q, year):
    current = q[q.year.eq(year)]
    if not len(current):
        return {}
    top = current.sort_values(
        ["train_gain", *gf.COORD], ascending=[False, True, True, True, True]
    )
    leaders = current[~current["overlap"]]
    group = [manual.Rule.from_row(r) for r in leaders.itertuples()]
    return {
        "maximum": manual.Rule.from_row(top.iloc[0]),
        "stable": group[0],
        "vote1": landscape.ballot(ac, group, 1),
        "vote2": landscape.ballot(ac, group, 2),
    }


def run_schedules(ac, q, kind, mode):
    a = ac.a
    dates = a.p.days
    schedules = {y: apply_models(ac, q, y) for y in range(2022, 2026)}
    rec = []
    daily = []
    orders = []
    material = []
    for year in [2023, 2024, 2025]:
        if not schedules[year]:
            continue
        start = begin_on(a, year + 1)
        for style in ("frozen", "walk"):
            if style == "walk" and year == 2025:
                continue
            for label in ("maximum", "stable", "vote1", "vote2"):
                roster = {}
                steps = range(year, 2026) if style == "walk" else [year]
                for y in steps:
                    first = begin_on(a, y + 1)
                    stop = (
                        begin_on(a, y + 2) if y < 2025 and style == "walk" else a.stop
                    )
                    plan = schedules[y].get(label, {})
                    for t in range(first, stop):
                        day = dates[t]
                        value = manual.chosen(plan, day)
                        if value is not None:
                            roster[day] = value
                if not roster:
                    continue
                h, o = gross.exact(ac, roster, begin=start)
                key = label + "_" + style + "_" + str(year)
                params = dict(objective=key, cut=year, style=style, policy=label)
                stats = gross.measure(h, o)
                for i in range(year + 1, 2027):
                    p = gross.measure(h, o, str(i) + "0101", str(i) + "1231")
                    stats.update({str(i) + "_" + k: v for k, v in p.items()})
                rec.append({**params, **stats})
                daily.append(h.assign(objective=key))
                if len(o):
                    orders.append(o.assign(objective=key))
                for day, rule in roster.items():
                    material.append(dict(objective=key, day=day, **asdict(rule)))
    return (
        pd.DataFrame(rec),
        pd.concat(daily, ignore_index=True),
        pd.concat(orders, ignore_index=True),
        pd.DataFrame(material),
    )


def baseline(a, ac, scope):
    rule = reference.set_control(ac, scope)
    records = []
    accounts = []
    tickets = []
    for year in [2022, 2023, 2024, 2025]:
        h, o = gross.exact(ac, rule, begin=begin_on(a, year + 1))
        records.append(dict(cut=year, **gross.measure(h, o)))
        accounts.append(h.assign(cut=year))
        tickets.append(o.assign(cut=year))
    root = gross.DIR / "local" / scope
    table(root / "control.csv", pd.DataFrame(records))
    table(root / "control.parquet", pd.concat(accounts, ignore_index=True))
    table(root / "trades.parquet", pd.concat(tickets, ignore_index=True))


def run(ac, kind, mode, scope):
    t = perf_counter()
    folder = gs.location(mode, scope, kind)
    gross_verify.read(mode, scope, kind)
    ac.attach(mode, scope, kind, gs.entries(mode, scope, kind))
    q = rank_years(ac, scope, kind, mode, folder)
    dest = gross.DIR / "local" / scope / kind / mode
    table(dest / "candidates.parquet", q)
    leaders = q[~q["overlap"]]
    table(dest / "leaders.csv", leaders)
    values, history, orders, book = run_schedules(ac, q, kind, mode)
    table(dest / "report.csv", values)
    table(dest / "daily.parquet", history)
    table(dest / "orders.parquet", orders)
    table(dest / "choices.parquet", book)
    dump(
        dest / "summary.json",
        dict(
            source=digest(folder / "acceptance.json"),
            candidates=len(q),
            leaders=len(leaders),
            schedules=len(values),
            seconds=perf_counter() - t,
        ),
    )
    print(
        kind,
        mode,
        values[values.cut.eq(2024)][["objective", "n", "win", "equity", "dd"]]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--kind", default="lagged")
    cli.add_argument("--pool", default="all")
    cli.add_argument(
        "--modes", nargs="+", default=["priority", "agree", "clear", "backed"]
    )
    cli.add_argument("--base", action="store_true")
    opt = cli.parse_args()
    init()
    a = panel.assets()
    ac = manual.Account(a)
    with gs.activate():
        if opt.base:
            baseline(a, ac, opt.pool)
            return
        for mode in opt.modes:
            run(ac, opt.kind, mode, opt.pool)
            gc.collect()


if __name__ == "__main__":
    main()
