"""形态表决的分期胜者、同组候选组合与跨年重启。资金比例仅用于相对净值。"""

from time import perf_counter
from types import SimpleNamespace
import numpy as np
import pandas as pd

from . import (
    bank,
    catalog_source as cs,
    early_settlement as es,
    nested,
    rank_changes as rc,
    rank_train as tr,
    relearn as rl,
    shape_summary as summary,
    shape_votes as sv,
)
from .common import init, digest, table, dump
from ..settings import require

BASE = summary.DIR / "2"
DIR = BASE / "portfolio"
PARAMETERS = ["id", "market", "cap", "sell"]
WIDTHS = (1, 3, 5, 10, 20, 50, 100)


def load(stage, feature=2):
    path = cs.DIR / stage
    src = rl.raw(stage == "past")
    with np.load(nested.read(path, "events.npz")) as f:
        t = SimpleNamespace(
            **{k: f[k] for k in ("days", "codes", "market", "status", "levels")}
        )
    require(
        np.array_equal(src.days, t.days) and np.array_equal(src.codes, t.codes),
        "窗口日历变化",
    )
    t.opening, t.mark = src.prices[-2:]
    t.events = np.arange(len(np.load(path / "sales.npy", mmap_mode="r")))
    t.sales = np.load(nested.read(path, "sales.npy"), mmap_mode="r")
    if stage == "past":
        t.sales = t.sales.copy()
    es.refresh(t, t.codes, stage)
    if feature is not None:
        with np.load(nested.read(sv.DIR / str(feature) / stage, "daily.npz")) as f:
            t.picks = f["picks"]
            require(
                np.array_equal(f["days"], t.days)
                and np.array_equal(f["codes"], t.codes),
                "票决序列日历变化",
            )
    return t


def prices(t, plan, raw, stage=2):
    # 先固定每个候选的唯一收盘计划，次日不再从第二名递补。
    p = np.where(t.market[plan.market.to_numpy()], raw, -1).astype(np.int16)
    row = np.arange(p.shape[1])
    ids = t.status[stage - 1, row, p]
    levels = t.levels[stage - 1, row, p]
    ev = (p >= 0) & (ids >= 0) & (levels <= plan.cap.to_numpy()[:, None])
    i, d = np.where(ev)
    sold = np.full_like(p, -1)
    sold[i, d] = t.sales[ids[i, d], plan.sell.to_numpy()[i]]
    require(
        (sold[i, d] >= d + 2).all()
        and (sold[i, d] <= len(t.days)).all()
        and (t.opening[d + 1, p[i, d]] > 0).all(),
        "成交日期或价格错误",
    )
    return p, sold, t.opening, t.mark


def coordinates():
    chosen = pd.read_parquet(nested.read(BASE / "transfer", "selected.parquet"))
    extra = []
    universes = {
        "past": 2021,
        "pre2020": 2021,
        "formation": 2024,
        "later": 2026,
        "recent": 2026,
    }
    for tag, year in universes.items():
        z = pd.read_csv(nested.read(BASE / "distribution" / tag, "max.csv"))
        for label in ["combined", "gain_first", "win_first", "safer"]:
            q = (
                z[z.objective == label]
                .sort_values(
                    ["maximum", "id", "market", "cap", "sell"],
                    ascending=[False, True, True, True, True],
                )
                .reset_index(drop=True)
            )
            extra.append(
                q[PARAMETERS + ["family"]].assign(
                    source=tag + "_" + label,
                    until=year,
                    rank=np.arange(len(q)) + 1,
                    within=q.groupby("family").cumcount() + 1,
                )
            )
    _, i = sv.spec()
    baseline = pd.DataFrame(
        [
            dict(
                id=i,
                market=33,
                cap=2,
                sell=44,
                source="default",
                until=0,
                rank=1,
                within=1,
                family="回撤保护",
            )
        ]
    )
    points = pd.concat(
        [
            chosen[PARAMETERS + ["family", "source", "until", "rank", "within"]],
            *extra,
            baseline,
        ],
        ignore_index=True,
    )
    points = points[(points["rank"] <= max(WIDTHS)) | (points.within == 1)].copy()
    key = (
        points[PARAMETERS]
        .drop_duplicates()
        .reset_index(drop=True)
        .rename_axis("index")
        .reset_index()
    )
    output = points.merge(key, on=PARAMETERS, validate="many_to_one")
    groups = []

    def include(bucket, kind, x):
        for row in x.itertuples(index=False):
            groups.append(
                dict(
                    bucket=bucket,
                    kind=kind,
                    source=row.source,
                    until=row.until,
                    order=row.rank,
                    slot=row.index,
                )
            )

    for name, p in output.groupby("source"):
        for n in WIDTHS:
            if n <= len(p):
                include(n, "前列", p[p["rank"] <= n])
        if p.family.nunique() == 5:
            include(5, "各族第一", p[p.within == 1])
    return output, key, pd.DataFrame(groups)


def evaluate(t, case, plan, price, year, stop, sections):
    first = max(0, int(t.days.searchsorted(str(year) + "0101")) - 1)
    hi = int(t.days.searchsorted(str(stop) + "0101"))
    idx = np.broadcast_to(np.arange(len(plan), dtype=np.int16)[:, None], price[0].shape)
    above = np.ones(idx.shape, bool)
    simulated = tr.simulate(idx, above, *price, first, hi)
    stats = bank.summarize(simulated)
    checks = []
    if case in summary.cross.SAMPLES:
        old = summary.load(case, 2)
        want = summary.results(plan, old)
        require(
            np.allclose(
                want[bank.DAILY], stats[bank.DAILY], atol=1.0e-10, rtol=1.0e-10
            ),
            "逐日和区间收益不同",
        )
        del old
    daily = []
    combined = []
    for (name, kind, total), sub in sections.groupby(["source", "kind", "bucket"]):
        ids = sub.sort_values("order").slot.to_numpy()
        require(len(ids) == total, "前列组合方法数不足")
        until = int(sub.until.iat[0])
        nav = simulated[0][ids].mean(axis=0)
        n = int(simulated[1][ids, -1].sum())
        w = int(simulated[2][ids, -1].sum())
        val = dict(
            source=name,
            kind=kind,
            size=total,
            begin=year,
            case=case,
            until=until,
            prior=until < year,
            n=n,
            w=w,
            win=w / n if n else np.nan,
            equity=nav[-1],
            dd=float(np.max(1.0 - nav / np.maximum.accumulate(np.maximum(nav, 1.0)))),
        )
        combined.append(val)
        if name in summary.LOOKS or total == 1:
            daily.append(
                pd.DataFrame(
                    dict(
                        source=name,
                        kind=kind,
                        size=total,
                        case=case,
                        day=t.days[first:hi],
                        nav=nav,
                    )
                )
            )
        if hi == len(t.days) and total == 1 and year in (2017, 2022, 2025):
            i = ids[0]
            rows = rc.recheck(
                idx[i],
                above[i],
                price,
                first,
                t.days,
                t.codes,
                stats.loc[i, bank.DAILY].to_numpy(float),
            )
            checks.extend(dict(**r, source=name, case=case) for r in rows)
    return (
        stats.assign(slot=plan["index"], case=case, begin=year),
        pd.DataFrame(combined),
        pd.concat(daily, ignore_index=True),
        pd.DataFrame(checks),
    )


def run():
    start = perf_counter()
    choices, key, baskets = coordinates()
    table(DIR / "selection.csv", choices)
    table(DIR / "rules.csv", summary.annotate(key))
    table(DIR / "groups.csv", baskets)
    parts = []
    for stage in rl.STAGES:
        t = load(stage)
        tup = prices(t, key, t.picks[key.id.to_numpy()])
        start_year = 2017 if stage == "past" else 2022
        end = start_year + 5
        periods = {
            tag: (lo, hi)
            for tag, (origin, lo, hi) in summary.cross.SAMPLES.items()
            if stage == origin
        }
        for begin in range(start_year, end):
            if (begin, end) not in periods.values():
                periods["start" + str(begin)] = (begin, end)
        for name, (lo, hi) in periods.items():
            parts.append(evaluate(t, name, key, tup, lo, hi, baskets))
            print(name, len(key), round(perf_counter() - start, 1), flush=True)
        del t, tup
    names = ["scores.parquet", "performance.csv", "daily.parquet", "orders.csv"]
    for i, name in enumerate(names):
        use = [x[i] for x in parts if len(x[i])]
        combined = pd.concat(use, ignore_index=True)
        table(DIR / name, combined)
        if i == 1:
            print(
                combined[
                    combined.source.isin(summary.LOOKS)
                    & combined.prior
                    & combined.case.isin(["recent", "later"])
                ]
                .groupby(["case", "source"])
                .equity.agg(["min", "median", "max"])
                .round(4)
                .to_string()
            )
    dump(
        DIR / "audit.json",
        dict(
            profiles=len(key),
            members=len(baskets),
            periods=len(parts),
            source=digest(__file__),
            files={
                p: digest(DIR / p)
                for p in [*names, "selection.csv", "rules.csv", "groups.csv"]
            },
        ),
    )


def main():
    init()
    run()


if __name__ == "__main__":
    main()
