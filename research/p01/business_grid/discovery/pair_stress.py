"""固定状态配对的全期敏感度。计入实际改变交易与没有改变交易的两种分布。"""

import argparse
from time import perf_counter
from numba import njit, prange
import numpy as np
import pandas as pd
from . import (
    bank,
    nested,
    pair_clock as clock,
    pair_cross as pc,
    pair_panel as pp,
    rank_train as tr,
    signal_history as sh,
    signal_stress as st,
    utility,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = pp.DIR / "changes"
TASKS = ("dates", "width", "market", "catalog", "issue", "formal")


@njit(cache=True, parallel=True)
def runs(plan, starts, p, s, opening, mark, oldp, olds):
    n = plan.shape[1]
    out = np.empty((len(plan), len(starts), 5))
    for i in prange(len(plan)):
        for y in range(len(starts)):
            wealth = peak = 1.0
            dd = 0.0
            w = count = 0
            t = starts[y]
            diff = 0
            while t + 1 < n and wealth > 0:
                k = plan[i, t]
                if k < 0:
                    t += 1
                    continue
                stop = s[k, t]
                j = p[k, t]
                if stop != olds[k, t] or (stop >= 0 and j != oldp[k, t]):
                    diff = 1
                if stop < 0:
                    t += 1
                    continue
                units = wealth / opening[t + 1, j]
                initial = wealth
                for h in range(t + 1, min(stop + 1, n)):
                    wealth = units * (opening[h, j] if h == stop else mark[h, j])
                    peak = max(wealth, peak)
                    dd = max(dd, 1 - wealth / peak)
                if stop < n:
                    count += 1
                    w += int(wealth > initial * (1 + 1.0e-12))
                t = stop
            out[i, y, 0] = count
            out[i, y, 1] = w
            out[i, y, 2] = wealth
            out[i, y, 3] = dd
            out[i, y, 4] = diff
    return out


def curves(early, old, z, plans, verify):
    sample = "past" if early else "recent"
    times, stop = clock.aligned(z, sample)
    prices = z.prices
    result = runs(plans, times, *prices, *old.prices[:2])
    if verify:
        for h, first in enumerate(times):
            sim = tr.simulate(plans, np.ones_like(plans, bool), *prices, first, stop)
            expected = bank.observe(*sim, 0, stop - first)
            require(
                np.allclose(result[:, h, :4], expected, atol=1e-10, rtol=1e-10),
                "配对压力复算差异",
            )
            same = result[:, h, 4] == 0
            if same.any():
                ref = plans[same]
                prior = tr.simulate(
                    ref, np.ones_like(ref, bool), *old.prices, first, stop
                )
                require(
                    all(
                        np.array_equal(before, now[same])
                        for before, now in zip(prior, sim, strict=True)
                    ),
                    "成交未变但净值不同",
                )
    return result


def cases(task):
    if task == "catalog":
        return st.catalogs()
    x, y = sh.original(True), sh.original(False)
    q, stream = (
        st.risk(task, x, y) if task in ("formal", "issue") else st.jobs(task, x, y)
    )
    return x, y, q, stream


def main():
    init()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=TASKS)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    task = args.task
    tic = perf_counter()
    root = DIR / (task + ("_trial" if args.limit else ""))
    ids = pd.read_csv(nested.read(pp.DIR, "ids.csv"))
    x, y, q, stream = cases(task)
    require(x.view[1] == y.view[1], "状态不同")
    a = pp.money(x, ids)
    b = pp.money(y, ids)
    table(root / "methods.csv", q)
    total = q.key.nunique()
    wanted = min(args.limit or total, total)
    checked = []
    items = []
    record = np.empty((wanted, len(ids), 9, 5), float)
    for j, (key, p, r, mods) in enumerate(stream):
        if j >= wanted:
            break
        if j == 0:
            require(
                all(
                    np.array_equal(i, m) and np.array_equal(u, v)
                    for t, k in ((p, x), (r, y))
                    for (i, u), (m, v) in zip(t.view[3], k.view[3], strict=True)
                ),
                "首个测试与基准不符",
            )
        verify = j in (0, 1, 12, 31, 75, 301, 658, wanted - 1)
        record[j, :, :4] = curves(True, x, p, a, verify)
        record[j, :, 4:] = curves(False, y, r, b, verify)
        if verify:
            checked.append(str(key))
        items.append(str(key))
        if j % 50 == 0 or j == wanted - 1:
            print(
                task,
                j + 1,
                wanted,
                key,
                record[j, 26, 4].round(4).tolist(),
                round(perf_counter() - tic, 2),
                flush=True,
            )
    require(
        len(items) == len(set(items)) == wanted
        and np.isfinite(record).all()
        and (record[0, :, :, 4] == 0).all(),
        "结果不完整",
    )
    df = pd.DataFrame(
        record.reshape(-1, 5), columns=["n", "w", "equity", "dd", "changed"]
    )
    df["changed"] = df.changed.astype(bool)
    df["id"] = np.tile(np.repeat(ids.id, 9), wanted)
    df["begin"] = np.tile(np.arange(2018, 2027), wanted * len(ids))
    df["case"] = np.repeat(np.arange(wanted), len(ids) * 9)
    df["win"] = df.w / df.n.replace(0, np.nan)
    df = utility.annotate(df)
    anchor = pd.read_parquet(nested.read(pp.DIR, "metrics.parquet"))
    test = anchor[(anchor.risk == 2) & (anchor.delay == 0)].sort_values(["id", "begin"])
    require(
        np.allclose(df.iloc[: len(test)][bank.DAILY], test[bank.DAILY]),
        "压力基准未对齐",
    )
    table(root / "scores.parquet", df)
    table(root / "mapping.csv", pd.DataFrame(dict(case=np.arange(wanted), key=items)))
    compare(df, root, task, items)
    dump(
        root / "audit.json",
        dict(
            task=task,
            profiles=len(ids),
            rows=len(df),
            checks=checked,
            source=digest(__file__),
            recipe=digest(st.__file__),
            base=digest(pp.DIR / "audit.json"),
            files={
                k: digest(root / k)
                for k in ("scores.parquet", "mapping.csv", "methods.csv", "groups.csv")
            },
        ),
    )


def compare(df, root, task, items):
    if task in ("issue", "formal"):
        from . import issue_runner as ir, announced_replay as ar

        folder = ar.DIR if task == "formal" else ir.DIR / "complete"
        t = pd.read_csv(nested.read(folder, "comparison.csv"))
        base = t[t.algo.eq("online")].copy()
        order = pd.Index(base.case.astype(str).drop_duplicates())
        base["case"] = pd.Index(items).get_indexer(base.case.astype(str))
        require((order.get_indexer(items) >= 0).all(), "风险对照缺失")
        by = ["begin", "case"]
    else:
        t = pd.read_csv(pc.rl.guarded.DIR / "fixed/controls.csv")
        base = t[t.algo.eq("online")]
        by = ["begin"]
    ref = utility.annotate(base)[by + ["combined"]].rename(
        columns={"combined": "target"}
    )
    scored = df[df.begin >= 2022].merge(ref, on=by, validate="many_to_one")
    require(len(scored) * 9 == len(df) * 5, "缺少对照")
    scored["ahead"] = scored.combined > scored.target
    rows = []
    for scope, q in (("all", scored), ("changed", scored[scored.changed])):
        t = (
            q.groupby(["id", "begin"])
            .agg(
                total=("case", "size"),
                ahead=("ahead", "sum"),
                median=("combined", "median"),
                worst=("combined", "min"),
                best=("combined", "max"),
                win=("win", "median"),
                multiple=("equity", "median"),
                dd=("dd", "median"),
                maxdd=("dd", "max"),
            )
            .reset_index()
        )
        rows.append(t.assign(scope=scope))
    table(root / "groups.csv", pd.concat(rows, ignore_index=True))


if __name__ == "__main__":
    main()
