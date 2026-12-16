"""逐项审阅年度重启领先规则。改变一个收盘日、一次交易机会、一个持有品种后完整重走。"""

from time import perf_counter
from unittest.mock import patch
import numpy as np
import pandas as pd
from . import (
    bank,
    nested,
    pair_clock as clock,
    pair_cross as pc,
    pair_select as ps,
    rank_train as tr,
    signal_history as sh,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

BASE = clock.DIR / "selection"
DIR = clock.DIR / "review"
KEY = ps.KEY


def population():
    s = pd.read_csv(nested.read(BASE, "ids.csv"))
    w = pd.read_parquet(nested.read(BASE, "across.parquet"))
    union = pd.concat([s[KEY], w[KEY]], ignore_index=True)
    ids = ps.plans(union)
    require(ids.iloc[: len(s)][KEY].equals(s[KEY]), "原配对顺序改变")
    ids = ids.merge(
        w[[*KEY, "allrisk", "edge_min", "edge_mean"]], how="left", validate="one_to_one"
    )
    ids["robust"] = ids.allrisk.eq(True)
    ids["across"] = ids.edge_min.notna()
    ids["main"] = ids.id < len(s)
    ids = ids.drop(columns="allrisk")
    return ids


def money(z, ids, delay=0):
    plans = np.stack(
        [pc.route(z.view[2][:, s.state], s.yes, s.no, delay) for s in ids.itertuples()]
    )
    return plans


def run_accounts(z, ids, early):
    sample = "past" if early else "recent"
    with patch.object(pc, "period", clock.aligned), patch.object(pc, "DIR", clock.DIR):
        report, orders, n = ps.analyze(z, sample, ids)
    first = clock.aligned(z, sample)[0][0]
    plans = money(z, ids)
    sim = tr.simulate(plans, np.ones_like(plans, bool), *z.prices, first, len(z.days))
    complete = report[
        report.delay.eq(0)
        & report.risk.eq(2)
        & report.begin.eq(2018 if early else 2022)
    ]
    require(
        np.allclose(bank.summarize(sim)[bank.DAILY], complete[bank.DAILY]),
        "账户与汇总不吻合",
    )
    np.savez_compressed(
        DIR / (sample + ".npz"),
        days=z.days[first:],
        route=plans[:, first:],
        nav=sim[0],
        n=sim[1],
        w=sim[2],
    )
    print(sample, len(report), len(orders), n, flush=True)
    return report, orders


def adjust(z, base, yes, no, active, control):
    p, s, op, mark = z.prices
    # 只需检查当晚至少一套有提议的日期。没有成交、或当晚仍有仓位时结果可不变。
    y = np.where(active, yes, no)
    other = np.where(active, no, yes)
    y[y == pc.N - 1] = -1
    other[other == pc.N - 1] = -1
    require(np.array_equal(y, base), "条件与原专家有异")
    t = np.arange(len(z.days))
    any_candidate = ((y >= 0) & (p[y, t] >= 0)) | ((other >= 0) & (p[other, t] >= 0))
    points = np.where((y != other) & any_candidate)[0]
    rows = []

    def estimate(path, kind, labels):
        if not len(path):
            return
        for k in range(0, len(path), 256):
            q = path[k : k + 256].astype(np.int32)
            v = bank.summarize(
                tr.simulate(q, np.ones_like(q, bool), *z.prices, 0, len(z.days))
            )
            rows.append(v.assign(change=kind, key=labels[k : k + 256]))

    flipped = np.tile(base, (len(points), 1))
    flipped[np.arange(len(points)), points] = other[points]
    estimate(flipped, "switch", z.days[points])
    traded = control[control.entry.ne("")]
    missed = z.days.searchsorted(traded.signal.to_numpy(str))
    disabled = np.tile(base, (len(missed), 1))
    disabled[np.arange(len(missed)), missed] = -1
    estimate(disabled, "skip", z.days[missed])
    codes = np.unique(traded.code)
    chosen = np.where(y >= 0, p[y, t], -1)
    banned = np.tile(base, (len(codes), 1))
    # 仅否决当日首选，不将当天原本的第二名提升为第一名。
    for r, code in enumerate(codes):
        banned[r, chosen == np.where(z.codes == code)[0][0]] = -1
    estimate(banned, "veto", codes)
    if not rows:
        return pd.DataFrame()
    result = pd.concat(rows, ignore_index=True)
    return result


def effects(z, ids, orders):
    plan = money(z, ids)
    sample = orders[(orders.begin == 2022) & orders["sample"].eq("recent")]
    rows = []
    for s in ids[ids.check].itertuples():
        observed = sample[sample.id == s.id]
        paths = adjust(z, plan[s.id], s.yes, s.no, z.view[2][:, s.state], observed)
        if len(paths):
            paths["id"] = s.id
            rows.append(paths)
    full = pd.concat(rows, ignore_index=True)
    table(DIR / "influence.parquet", full)
    return full


def report(results, orders, shocks, ids):
    reference = utility.annotate(pd.read_csv(pc.rl.guarded.DIR / "fixed/controls.csv"))
    level = reference[reference.algo.eq("online")].set_index("begin").combined
    x = results[(results.delay == 0) & (results.risk == 2)].copy()
    x["margin"] = x.combined - x.begin.map(level)
    target = x[x.begin == 2022].copy()
    summary = ids.merge(
        target.drop(columns=["sample", "risk", "delay", "begin"]), validate="one_to_one"
    )
    for year in (2018, 2025, 2026):
        prefix = str(year) + "_"
        tab = (
            x[x.begin == year]
            .set_index("id")[["n", "w", "win", "equity", "dd", "combined"]]
            .add_prefix(prefix)
        )
        summary = summary.join(tab, on="id", validate="one_to_one")
    delay = results[
        (results.begin == 2022) & (results.delay == 1) & (results.risk == 2)
    ].set_index("id")
    summary = summary.join(
        delay[["equity", "win", "dd", "combined"]].add_prefix("delay_"),
        on="id",
        validate="one_to_one",
    )
    detail = orders[(orders.begin == 2022) & orders.exit.ne("")].copy()
    detail["won"] = detail.net > 1e-12
    counts = detail.groupby(["id", "truth"]).agg(
        entered=("code", "size"),
        win=("won", "sum"),
        multiple=("net", lambda x: (1 + x).prod()),
    )
    for side in (False, True):
        summary = summary.join(
            counts.xs(side, level=1).add_prefix("yes_" if side else "no_"),
            on="id",
            validate="one_to_one",
        )
    require(
        (
            summary.n == summary.yes_entered.fillna(0) + summary.no_entered.fillna(0)
        ).all(),
        "分侧交易数不同",
    )
    actual = summary[summary.across]
    d = x[x.begin >= 2022].groupby("id").margin.min()
    require(np.allclose(actual.edge_min, d.loc[actual.id]), "跨年最低分变化")
    shocks = shocks.merge(
        target[["id", "equity", "combined"]].rename(
            columns={"equity": "origin", "combined": "baseline"}
        ),
        validate="many_to_one",
    )
    shocks["changed"] = (shocks.equity - shocks.origin).abs() > 1.0e-8
    shocks["ahead"] = shocks.combined > level[2022]
    summary = summary.set_index("id")
    for kind, group in shocks.groupby("change"):
        stats = group.groupby("id").agg(
            total=("key", "size"),
            changed=("changed", "sum"),
            floor=("combined", "min"),
            ahead=("ahead", "mean"),
            least=("equity", "min"),
            worst=("dd", "max"),
        )
        worst = group.loc[group.groupby("id").combined.idxmin()].set_index("id").key
        summary = summary.join(
            stats.assign(point=worst).add_prefix(kind + "_"), validate="one_to_one"
        )
    table(DIR / "overview.csv", summary.reset_index())
    return summary


def main():
    init()
    tic = perf_counter()
    ids = population()
    past = sh.original(True)
    ids["name"] = np.array(past.view[1])[ids.state]
    table(DIR / "ids.csv", ids)
    a = run_accounts(past, ids, True)
    del past
    z = sh.original(False)
    b = run_accounts(z, ids, False)
    results = pd.concat([a[0], b[0]], ignore_index=True)
    orders = pd.concat([a[1], b[1]], ignore_index=True)
    table(DIR / "metrics.parquet", results)
    table(DIR / "orders.parquet", orders)
    shocks = effects(z, ids, orders)
    q = report(results, orders, shocks, ids)
    dump(
        DIR / "audit.json",
        dict(
            paths=len(results),
            orders=len(orders),
            shocks=len(shocks),
            source=digest(__file__),
            files={
                p.name: digest(p)
                for p in DIR.iterdir()
                if p.suffix in (".npz", ".parquet", ".csv")
            },
        ),
    )
    print(len(ids), len(shocks), round(perf_counter() - tic, 1), flush=True)
    print(
        q.loc[
            [2, 5, 6, 7, 8, 26, 27, 28],
            [
                "yes",
                "no",
                "n",
                "w",
                "equity",
                "dd",
                "2018_equity",
                "2018_dd",
                "switch_floor",
                "skip_floor",
                "veto_floor",
            ],
        ]
        .round(3)
        .to_string(),
        flush=True,
    )


if __name__ == "__main__":
    main()
