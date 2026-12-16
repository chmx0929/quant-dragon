"""对由 2024 年末选出的固定分工双仓做逐笔、权重和阈值复核。"""

from time import perf_counter
import argparse
import numpy as np
import pandas as pd
from . import (
    bank,
    basket,
    blend_grid as bg,
    cascade,
    gross,
    meter,
    pilots,
    reliability as rel,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

OUTLINE = (
    "双仓",
    "各半同概念互斥",
    "年度三买点",
    "年度四买点",
    "双仓每晚一只",
    "年末选三仓",
)
DESIGNS = (
    ("14_567", 0, 2, 2, False),
    ("14_567", 0, 2, 2, True),
    ("14_259_567", 1, 1, 0, False),
    ("14_30_259_567", 1, 1, 0, False),
    ("14_30_259_567", 1, 2, 0, False),
    ("30_14_567", 0, 3, 2, False),
)
YEARS = (2022, 2023, 2024, 2025, 2026)
BASKET_FIELDS = ("priority", "annual", "seats", "kind", "themes")


def fixed(design):
    cfg = design[0]
    ids = [
        basket.target(cfg, **dict(zip(BASKET_FIELDS, spec, strict=True)))
        for spec in DESIGNS
    ]
    rows = pd.read_csv(gross.DIR / "basket/ranking.csv")
    winner = rows.query(
        "through==2024 and group=='多持仓' and objective=='combined'"
    ).iloc[0]
    require(winner.id == ids[0], "2024 年末双仓选择变化")
    return ids


def assess(b, folder):
    design = basket.layout(b)
    classes = basket.contexts(b)
    ids = fixed(design)
    orders = []
    paths = []
    results = []
    weights = []
    old = pd.read_csv(gross.DIR / "basket/results.csv", float_precision="round_trip")
    for label, key in zip(OUTLINE, ids, strict=True):
        for yr in YEARS:
            start = max(b.stamp(str(yr) + "0101") - 1, 0)
            nobs = b.size[1] - start
            nav, n, w, roster = basket.unit(b, design, classes, key, start)
            trades = basket.verify(b, design, classes, key, start, b.size[1])
            orders.append(trades.assign(algo=label, begin=yr))
            indices = pd.DataFrame(dict(day=b.dates[start:], nav=nav, n=n, w=w))
            paths.append(indices.assign(algo=label, begin=yr))
            original = old.loc[(old.begin == yr) & (old.id == key)].iloc[0]
            score = gross.measure(indices, trades)
            require(
                all(abs(score[k] - original[k]) < 1.0e-10 for k in gross.METRICS),
                "逐笔与矩阵结果不符",
            )
            results.append(dict(algo=label, begin=yr, id=key, **score))
            if label == OUTLINE[0]:
                component = np.full((2, nobs), np.nan)
                for i in range(2):
                    routes = np.full(b.size[1], -1, np.int16)
                    routes[start:] = roster[i]
                    h, o = b.recheck(routes, start, miss=True)
                    component[i] = h.nav
                    require(o.expert.eq([14, 567][i]).all(), "买点分工变化")
                require(
                    np.allclose(
                        nav, component.mean(axis=0), rtol=1.0e-11, atol=1.0e-11
                    ),
                    "初始各半不符",
                )
                for pct in range(5, 100, 5):
                    mix = component[0] * pct / 100 + component[1] * (1 - pct / 100)
                    weights.append(
                        dict(
                            begin=yr,
                            first=pct,
                            **gross.measure(indices.assign(nav=mix), trades),
                        )
                    )
    t = pd.concat(orders, ignore_index=True)
    frame = utility.annotate(pd.DataFrame(results))
    table(folder / "daily.parquet", pd.concat(paths, ignore_index=True))
    table(folder / "orders.parquet", t)
    table(folder / "comparison.csv", frame)
    table(folder / "weights.csv", utility.annotate(pd.DataFrame(weights)))
    ledger = pilots.check_proofs(b.a, t, folder)
    print("checked", len(t), "signals", len(ledger), flush=True)
    print(
        frame[frame.begin.eq(2025)].iloc[:, :8].round(4).to_string(index=False),
        flush=True,
    )


def resample(folder, rounds):
    h = pd.read_parquet(folder / "daily.parquet")
    reference = rel.read("focus")
    out = []
    for year in (2022, 2025):
        base, orders, _ = rel.parts("online", year, reference)
        calendar = base.day.to_list()
        # 重启前收盘是零收益的决策时点，不算作自然月。
        remove = int(str(year) > calendar[0][:4])
        raw = [rel.panel_values(base, orders)]
        for label in OUTLINE:
            use = h[(h.algo == label) & (h.begin == year)]
            require(use.day.to_list() == calendar, "配对窗口错位")
            raw.append(
                np.column_stack(
                    [
                        use.nav.to_numpy() / np.r_[1.0, use.nav.to_numpy()[:-1]],
                        np.diff(use.n, prepend=0),
                        np.diff(use.w, prepend=0),
                    ]
                )
            )
        matrix = np.stack(raw)[:, remove:]
        for nmonths in (1, 3, 6):
            rng = np.random.default_rng(rel.SEED + year * 8 + nmonths)
            windows = rel.generate(base.iloc[remove:], rounds, nmonths, rng)
            simulated = rel.block_paths(matrix, windows)
            for i, label in enumerate(OUTLINE, 1):
                valid = (simulated[i, :, 4] > 0) & (simulated[0, :, 4] > 0)
                diff = simulated[i, valid] - simulated[0, valid]
                stats = dict(
                    year=year, algo=label, months=nmonths, valid=int(valid.sum())
                )
                for j, k in enumerate(("equity", "win", "dd", "combined")):
                    s = diff[:, j]
                    stats[k] = float((s < 0 if k == "dd" else s > 0).mean())
                    stats[k + "_low"] = np.quantile(s, 0.05)
                    stats[k + "_high"] = np.quantile(s, 0.95)
                out.append(stats)
    table(folder / "resampling.csv", pd.DataFrame(out))


def variants(b, e):
    m = len(e)
    order = np.empty((m, b.size[1], 2), np.int16)
    order[:, :, 0] = np.arange(m)[:, None]
    order[:, :, 1] = np.arange(m)[:, None] + m
    frame = pd.DataFrame(
        [
            dict(key=i, seats=2, kind=2, themes=False, axis=tag, step=delta)
            for i, (tag, delta) in enumerate(e)
        ]
    )
    return frame, order, order[:, 0].copy()


def fine(a, folder):
    param = pd.read_csv(cascade.root() / "parameters.csv", float_precision="round_trip")
    ids = param[param["index"].eq(265720) & param.rule.isin([14, 567])].index.to_list()
    require(param.loc[ids, "rule"].to_list() == [14, 567], "双仓买点映射异常")
    src = pd.read_csv(folder / "comparison.csv", float_precision="round_trip")
    e = meter.options()
    checks = []
    baseline = utility.annotate(
        pd.read_csv(gross.DIR / "fixed/controls.csv", float_precision="round_trip")
    )
    with meter.library(a, param, ids, e) as b:
        alternatives = variants(b, e)
        classes = basket.contexts(b)
        for yr in YEARS:
            first = max(0, b.stamp(str(yr) + "0101") - 1)
            stats = bank.summarize(
                basket.run_all(b, alternatives, classes, start=first)
            )
            reference = src[(src.algo == OUTLINE[0]) & (src.begin == yr)].iloc[0]
            require(
                all(
                    abs(reference[k] - stats.loc[0, k]) < 1.0e-10 for k in gross.METRICS
                ),
                "双仓基准不符",
            )
            for key in range(len(e)):
                basket.verify(b, alternatives, classes, key, first, b.size[1])
            b0 = baseline[baseline.begin.eq(yr)].combined.iat[0]
            result = (
                alternatives[0].join(stats).assign(begin=yr, ahead=stats.combined > b0)
            )
            print(
                "variations",
                yr,
                len(result) - 1,
                int(result.ahead.iloc[1:].sum()),
                flush=True,
            )
            checks.append(result)
    table(folder / "perturbation.csv", pd.concat(checks, ignore_index=True))


def main():
    c = argparse.ArgumentParser()
    c.add_argument("--rounds", type=int, default=5000)
    c.add_argument("--only", choices=["fine", "stats", "all"], default="all")
    args = c.parse_args()
    init()
    tic = perf_counter()
    folder = gross.DIR / "duo"
    with bg.active("lagged"):
        a = bg.sources("lagged")
        if args.only != "fine":
            b = bank.restore("technical", a)
            assess(b, folder)
            del b
            resample(folder, args.rounds)
        if args.only != "stats":
            fine(a, folder)
    dump(
        folder / "check.json",
        dict(
            rounds=args.rounds,
            seconds=round(perf_counter() - tic, 2),
            paths={
                k: digest(folder / k)
                for k in (
                    "daily.parquet",
                    "weights.csv",
                    "resampling.csv",
                    "orders.parquet",
                    "comparison.csv",
                    "ledger.csv",
                    "perturbation.csv",
                )
                if (folder / k).exists()
            },
        ),
    )


if __name__ == "__main__":
    main()
