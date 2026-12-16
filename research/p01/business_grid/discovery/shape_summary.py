"""汇总形态投票的每个卖点和分期迁移。全段最高点只用于说明选择空间大小。"""

from time import perf_counter
import argparse
from types import SimpleNamespace
import json

import numpy as np
import pandas as pd

from . import (
    bank,
    catalog_source as cs,
    guarded,
    nested,
    shape_cross as cross,
    shape_select_kernel as kernel,
    shape_source as source,
    shape_votes as votes,
    utility,
)
from .common import digest, dump, init, table
from ..settings import require

DIR = cross.DIR.parent / "selection"
LOOKS = ("past", "pre2020", "formation", "dual", "triple", "stable21", "stable24")
ONLY21 = ("past", "pre2020", "dual", "stable21")
STATS = [
    "count",
    "empty",
    "loss",
    "closed",
    "ahead",
    "profitable",
    "win_half",
    "ahead30",
    "all_weights30",
]
SEED = 202612160537


def benchmark(tag):
    if tag in ("past", "pre2020"):
        return None
    start = 2025 if tag == "later" else 2022
    base = guarded.DIR / "fixed"
    if tag == "formation":
        daily = pd.read_parquet(base / "accounts.parquet")
        trades = pd.read_parquet(base / "orders.parquet")
        done = trades[
            (trades.algo == "online")
            & (trades.begin == 2022)
            & trades.exit.between("20220101", "20241231")
        ]
        h = daily[
            (daily.algo == "online") & (daily.begin == 2022) & (daily.day <= "20241231")
        ]
        require(len(h) == 726 and len(done) == h.sells.sum(), "对照期交易缺失")
        a = pd.DataFrame(
            [
                dict(
                    n=len(done),
                    w=int((done.net > 0).sum()),
                    equity=h.nav.iloc[-1],
                    dd=(1.0 - h.nav / h.nav.cummax()).max(),
                )
            ]
        )
    else:
        a = pd.read_csv(base / "controls.csv")
        a = a[(a.begin == start) & a.algo.eq("online")]
    return utility.annotate(a).iloc[0].to_dict()


def load(tag, stage, verify=True):
    result = cross.DIR / str(stage) / tag
    meta = json.loads((result / "audit.json").read_bytes())
    folder = source.DIR / str(stage) / cross.SAMPLES[tag][0]
    require(
        meta["signatures"]["input"] == digest(folder / "audit.json"), "形态索引有误"
    )
    path = nested.read(result, "scores.npy") if verify else result / "scores.npy"
    scores = np.load(path, mmap_mode="r")
    with np.load(nested.read(folder, "index.npz")) as x:
        mapping = x["mapping"]
    require(
        meta["series"] == len(scores)
        and mapping.min() == 0
        and mapping.max() + 1 == len(scores),
        "缺少回测坐标",
    )
    return SimpleNamespace(tag=tag, meta=meta, scores=scores, mapping=mapping)


def annotate(points):
    spec, primary = votes.spec()
    sellers = (
        pd.read_csv(nested.read(cs.DIR / "recent", "exits.csv"))
        .rename_axis("sell")
        .reset_index()
    )
    markets = pd.read_csv(
        nested.read(cs.DIR / "recent", "markets.csv")
    ).market.to_numpy()
    points = points.copy()
    points["market_name"] = markets[points.market]
    points["open_bp"] = np.array(source.GAPS)[points.cap]
    points["base"] = (
        (points.id == primary)
        & (points.market == source.BASE[0])
        & (points.cap == source.BASE[1])
        & (points.sell == source.BASE[2])
    )
    return points.merge(spec, on="id", validate="many_to_one").merge(
        sellers, on="sell", validate="many_to_one"
    )


def results(points, z):
    a = z.mapping[points.id.to_numpy(), points.market.to_numpy(), points.cap.to_numpy()]
    raw = z.scores[a, points.sell.to_numpy()]
    stats = pd.DataFrame({k: raw[k] for k in bank.DAILY})
    stats["win"] = stats.w / stats.n.replace(0, np.nan)
    return utility.annotate(stats)


def scan(tag, stage, limit):
    tic = perf_counter()
    z = load(tag, stage)
    total = z.mapping.size
    order = z.mapping.ravel()
    freq = np.bincount(order).astype(np.int64)
    ident = np.full(len(z.scores), total, dtype=np.int64)
    np.minimum.at(ident, order, np.arange(total))
    require(
        (freq >= 1).all() and np.array_equal(np.arange(len(freq)), order[ident]),
        "等价序列有误",
    )
    base = benchmark(tag)
    target = np.array([float(base[c]) if base else np.inf for c in utility.CHOICES])
    target_stats = np.zeros((419, len(STATS)), np.int64)
    target_hist = np.zeros((419, 341), np.int64)
    best = np.full((419, 4), -1, np.int64)
    maxima = np.full((419, 4), -1.0e8)
    step = 8192
    end = min(limit, len(freq)) if limit else len(freq)
    for a in range(0, end, step):
        b = min(a + step, end)
        idx, val, num, freqs = kernel.overview(z.scores, freq, a, b, target)
        target_stats += num
        target_hist += freqs
        use = val > maxima
        best[use] = idx[use]
        maxima[use] = val[use]
        if b == end or a % (step * 20) == 0:
            print(tag, b, end, round(perf_counter() - tic, 2), flush=True)
    hist = target_hist.sum(0)
    totals = target_stats.sum(0)
    expected = int(freq[:end].sum()) * 419
    require(
        totals[0] == expected == totals[1:4].sum()
        and hist.sum() == totals[3]
        and (best >= 0).all(),
        "计数不符",
    )
    sell, which = np.indices(best.shape)
    profile, market, cap = np.unravel_index(ident[best.ravel()], z.mapping.shape)
    points = pd.DataFrame(
        dict(
            id=profile,
            market=market,
            cap=cap,
            sell=sell.ravel(),
            objective=np.array(utility.CHOICES)[which.ravel()],
            maximum=maxima.ravel(),
        )
    )
    stats = results(points, z)
    measured = stats[list(utility.CHOICES)].to_numpy()[
        np.arange(len(stats)), which.ravel()
    ]
    require(
        np.allclose(measured, points.maximum, rtol=1.0e-10, atol=1.0e-10),
        "极值还原有误",
    )
    records = annotate(pd.concat([points, stats], axis=1)).sort_values(
        "maximum", ascending=False, kind="stable"
    )
    bestrow = records[records.objective.eq("combined")].iloc[0]
    print(tag, dict(zip(STATS, totals.tolist(), strict=True)), flush=True)
    print(
        bestrow[
            ["id", "market", "cap", "sell", "n", "w", "equity", "dd", "combined"]
        ].to_dict(),
        flush=True,
    )
    if limit:
        return
    output = DIR / str(stage) / "distribution" / tag
    table(output / "max.csv", records)
    table(
        output / "counts.csv",
        pd.DataFrame(target_stats, columns=STATS).rename_axis("sell").reset_index(),
    )
    table(
        output / "hist.csv",
        pd.DataFrame(dict(bucket=np.arange(len(hist)) / 10.0 - 20, count=hist)),
    )
    np.savez_compressed(output / "hist.npz", sellers=target_hist)
    dump(
        output / "audit.json",
        dict(
            stage=stage,
            tag=tag,
            benchmark=base,
            totals=dict(zip(STATS, totals.tolist(), strict=True)),
            years=cross.SAMPLES[tag][1:],
            actual=end * 419,
            source=digest(__file__),
            kernel=digest(kernel.__file__),
            files={
                k: digest(output / k)
                for k in ("max.csv", "counts.csv", "hist.csv", "hist.npz")
            },
        ),
    )


def transfer(stage, limit):
    tic = perf_counter()
    rules = pd.read_csv(nested.read(cs.DIR / "past", "exits.csv"))
    groups, labels, nearest = kernel.nearest(rules)
    out = DIR / str(stage) / "transfer"
    past, late, form = [load(tag, stage) for tag in LOOKS[:3]]
    require(np.array_equal(past.mapping, late.mapping), "分段索引顺序变化")
    peers = kernel.adjacent(6, 37, 5)
    prev = past.mapping.reshape(-1, len(peers))
    recent = form.mapping.reshape(-1, len(peers))
    nblock = len(prev)
    end = min(limit, nblock) if limit else nblock
    trial = []
    values = []
    for j in range(0, end, 24):
        top = min(j + 24, end)
        place, ranks = kernel.select(
            past.scores,
            late.scores,
            form.scores,
            prev[j:top],
            recent[j:top],
            peers,
            nearest,
            groups,
            len(labels),
        )
        trial.append(place)
        values.append(ranks)
        if top == end or j % 120 == 0:
            print(j, top, end, round(perf_counter() - tic, 1), flush=True)
    ids = np.vstack(trial)
    ranks = np.vstack(values)
    block, family, method = np.where(ids >= 0)
    place = ids[block, family, method]
    row, market, cap, sell = np.unravel_index(place, (6, 37, 5, 419))
    ix = pd.DataFrame(
        dict(
            id=block * 6 + row,
            market=market,
            cap=cap,
            sell=sell,
            source=np.array(LOOKS)[method],
            fitness=ranks[block, family, method],
            bucket=block,
            subset=labels[family],
        )
    )
    ix["until"] = np.where(ix.source.isin(ONLY21), 2021, 2024)
    ix["line"] = np.arange(len(ix))
    ix = ix.sort_values(
        ["source", "fitness", "id", "market", "cap", "sell"],
        ascending=[True, False, True, True, True, True],
    )
    ix["rank"] = ix.groupby("source").cumcount() + 1
    ix["within"] = ix.groupby(["source", "subset"]).cumcount() + 1
    ix = annotate(ix)
    require((ix.subset == ix.family).all(), "卖点族错误")
    if limit:
        print(
            ix[ix["rank"].eq(1)][["source", "fitness", "id", "sell"]].to_string(
                index=False
            )
        )
        return
    table(out / "selected.parquet", ix)
    table(
        out / "closest.csv",
        pd.DataFrame(nearest, columns=["near1", "near2"])
        .rename_axis("sell")
        .reset_index(),
    )
    dump(
        out / "audit.json",
        dict(
            stage=stage,
            items=len(ix),
            lookups=end * 6 * 37 * 5 * 419,
            methods=LOOKS,
            inputs={
                v.tag: digest(cross.DIR / str(stage) / v.tag / "audit.json")
                for v in (past, late, form)
            },
            code=digest(__file__),
            kernel=digest(kernel.__file__),
            files={f: digest(out / f) for f in ("selected.parquet", "closest.csv")},
        ),
    )


def assess(stage):
    folder = DIR / str(stage)
    ix = pd.read_parquet(
        nested.read(folder / "transfer", "selected.parquet")
    ).reset_index(drop=True)
    rows = []
    for name in cross.SAMPLES:
        best = (
            pd.read_csv(nested.read(folder / "distribution" / name, "max.csv"))
            .query("objective=='combined'")
            .iloc[0]
        )
        rows.append(
            dict(
                id=int(best.id),
                market=int(best.market),
                cap=int(best.cap),
                sell=int(best.sell),
                source="seen_" + name,
                until=cross.SAMPLES[name][2] - 1,
                rank=1,
            )
        )
    i, j, k = source.BASE
    rows.append(
        dict(
            id=votes.spec()[1],
            market=i,
            cap=j,
            sell=k,
            source="default",
            until=0,
            rank=1,
        )
    )
    selected = pd.concat([ix, annotate(pd.DataFrame(rows))], ignore_index=True)
    stats = []
    for name in cross.SAMPLES:
        p = load(name, stage)
        q = results(selected, p)
        q["period"] = name
        q["transfer"] = selected.until < cross.SAMPLES[name][1]
        q["primary"] = ((selected.until == 2021) & (name == "recent")) | (
            (selected.until == 2024) & (name == "later")
        )
        stats.append(pd.concat([selected, q], axis=1))
        del p
    report = pd.concat(stats, ignore_index=True)
    where = report.source.eq("seen_" + report.period)
    check = report[where]
    require(
        len(check) == len(cross.SAMPLES)
        and all(
            np.abs(
                float(g.combined)
                - float(report.loc[report.period == g.period, "combined"].max())
            )
            < 1e-9
            for g in check.itertuples()
        ),
        "最高分还原不符",
    )
    dest = folder / "evaluation"
    top = report[report["rank"].eq(1)]
    table(dest / "all.parquet", report)
    table(dest / "leaders.csv", top)
    table(dest / "family.csv", report[report.within.eq(1)])
    table(
        dest / "group.csv",
        report[(report.primary) & report.source.isin(LOOKS)]
        .groupby("source")
        .agg(
            points=("n", "size"),
            wins=("w", "sum"),
            trades=("n", "sum"),
            p25=("combined", lambda v: v.quantile(0.25)),
            mid=("combined", "median"),
            p75=("combined", lambda v: v.quantile(0.75)),
            profit=("equity", "median"),
            drawdown=("dd", "median"),
        )
        .reset_index(),
    )
    dump(
        dest / "audit.json",
        dict(
            periods=len(cross.SAMPLES),
            records=len(report),
            source=digest(__file__),
            files={
                p: digest(dest / p)
                for p in ("all.parquet", "leaders.csv", "family.csv", "group.csv")
            },
        ),
    )
    print(
        top[top.primary & top.source.isin(LOOKS)][
            [
                "source",
                "id",
                "market",
                "cap",
                "sell",
                "period",
                "n",
                "w",
                "equity",
                "dd",
                "combined",
            ]
        ]
        .round(4)
        .to_string(index=False)
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", nargs="+", choices=[*cross.SAMPLES, "transfer", "assess"])
    cli.add_argument("--stage", type=int, default=2)
    cli.add_argument("--limit", type=int, default=0)
    opts = cli.parse_args()
    init()
    for task in opts.task:
        if task == "transfer":
            transfer(opts.stage, opts.limit)
        elif task == "assess":
            assess(opts.stage)
        else:
            scan(task, opts.stage, opts.limit)


if __name__ == "__main__":
    main()
