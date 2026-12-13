"""谦抑检验。历史分段重抽、集中度、参数相邻性与同轮随机角色。不能作为独立样本。"""

from __future__ import annotations

import argparse
import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import (
    END,
    POOLS,
    OUT,
    panel,
)
from research.concept_roles.rotation.stats import Result
from . import frontier, group, placebo, policy, portfolio, report, stress, study

FOLDER = frontier.FOLDER
LOWS = (5.0, 5.5, 6.0, 6.5)
SEED = 701219


def shuffle_group(x, a, state, trial, seed):
    r = x.reg
    rand = placebo.permute(r.mask, r.cols, seed)
    if trial == "mask":
        rel = group.relations(r.cols, rand, r.times, r.invalid, x.ids, 1, 120)
    elif trial == "fixed":
        rel = x.obs.rel
    else:
        raise ValueError("未知打乱")
    f, _ = group.behavior(
        x.ids, rel, r.cols, rand, r.times, r.invalid, state, x.p.ret, 2, 0.01
    )
    return stress.tune_exit(x, a, (f & policy.WEAK) != 0)


def random_roles(p, x, assets, n):
    plans = [stress.first(x, low) for low in LOWS]
    state = group.prices(p)
    results = []
    for test in ("original", "fixed", "mask"):
        for i in range(1 if test == "original" else n):
            cue = (
                (x.cue[:, 0, 19], x.cause[:, 0, 19])
                if test == "original"
                else shuffle_group(x, assets, state, test, SEED + i)
            )
            for lo, plan in zip(LOWS, plans):
                results.append(
                    dict(
                        source=x.source,
                        low=lo,
                        test=test,
                        draw=i,
                        **stress.evaluate(x, plan, cue),
                    )
                )
        print(x.source, test, len(results), flush=True)
    return pd.DataFrame(results)


def random_report(d):
    results = []
    for (source, low), g in d.groupby(["source", "low"]):
        actual = g[g.test == "original"].iloc[0]
        for kind, z in g[g.test != "original"].groupby("test"):
            all_values = d[(d.source == source) & (d.test == kind)]
            for period in ("full", "review", "train", "screen"):
                key = period + "_total"
                vals = z[key]
                better = vals >= actual[key] - 1e-10
                best = all_values.groupby("draw")[key].max()
                results.append(
                    dict(
                        source=source,
                        low=low,
                        kind=kind,
                        period=period,
                        n=len(z),
                        actual=actual[key],
                        median=vals.median(),
                        p05=vals.quantile(0.05),
                        p95=vals.quantile(0.95),
                        beat=int(better.sum()),
                        share=float(better.mean()),
                        best_of_four_share=float((best >= actual[key] - 1e-10).mean()),
                    )
                )
    return pd.DataFrame(results)


def resampled(x, length=20, seed=SEED, n=10000):
    """重抽配对日对数收益差，报告换算至 242 个交易日的相对增长率。保留块内相邻性。"""
    m = len(x)
    if not 1 <= length <= m:
        raise ValueError("分块长度越界")
    rng = np.random.default_rng(seed)
    offsets = rng.integers(0, m, (n, (m + length - 1) // length))
    extended = np.r_[0, np.cumsum(np.r_[x, x[:length]])]
    sizes = np.minimum(length, m - length * np.arange(offsets.shape[1]))
    returns = (extended[offsets + sizes] - extended[offsets]).sum(axis=1)
    y = np.expm1(returns * 242 / m)
    low, high = np.quantile(y, [0.025, 0.975])
    return dict(
        days=m,
        block=length,
        draws=n,
        annual=np.expm1(np.sum(x) * 242 / m),
        p025=low,
        p975=high,
        positive=np.mean(y > 0),
    )


def comparisons():
    outcomes = {}
    p01 = Result.load(OUT / "p01" / "standard")
    reference = {"P01": p01, "rotate": Result.load(OUT / "p01" / "standard.rotate")}
    for src in POOLS:
        for name in ("locked", "coverage", "base", "safety"):
            outcomes[name + "-" + src] = Result.load(
                OUT / "diagnostics" / (name + "-" + src)
            )
        for low in LOWS:
            key = frontier.tag(src, low)
            outcomes[key] = Result.load(FOLDER / key)
        for spec in [(9, 8, 19), (9, 0, 0)]:
            key = report.tag("standard", src, spec)
            outcomes[key] = Result.load(report.ACCOUNTS / key)
    dist = []
    influence = []
    for name, q in {**outcomes, **reference}.items():
        nav = q.nav.nav.to_numpy(float)
        x = np.diff(np.log(np.r_[1.0, nav]))
        tx = q.orders[q.orders.exit != ""].copy()
        net = tx.net.to_numpy(float)
        positive = net > 1e-10
        n = len(tx)
        success = positive.mean()
        v = 1.96
        half = (
            v
            * np.sqrt(success * (1 - success) / n + v * v / (4 * n * n))
            / (1 + v * v / n)
        )
        center = (success + 0.5 * v * v / n) / (1 + v * v / n)
        month = pd.Series(x).groupby(q.nav.day.astype(str).str[:6].to_numpy()).sum()
        year = pd.Series(x).groupby(q.nav.day.astype(str).str[:4].to_numpy()).sum()
        logs = (
            np.log1p(net)
            if np.all(net > -1)
            and (name.startswith(("lower", "standard")) or name in reference)
            else None
        )
        row = dict(
            case=name,
            trades=n,
            hit=success,
            wilson_lower=center - half,
            wilson_upper=center + half,
            n_names=tx.code.nunique(),
            best_year=year.idxmax(),
            best_month=month.idxmax(),
            ex_year=np.expm1(x.sum() - year.max()),
            ex_month=np.expm1(x.sum() - month.max()),
            ex_three_months=np.expm1(x.sum() - month.nlargest(3).clip(lower=0).sum()),
            profitable_months=int((month > 1e-10).sum()),
            losing_months=int((month < -1e-10).sum()),
            largest=net.max(),
            smallest=net.min(),
        )
        if logs is not None:
            by_name = pd.Series(logs).groupby(tx.code.to_numpy()).sum()
            row.update(
                best_name=by_name.idxmax(),
                ex_name=np.expm1(x.sum() - by_name.max()),
                ex_best_three_names=np.expm1(
                    x.sum() - by_name.nlargest(3).clip(lower=0).sum()
                ),
            )
            for count in (1, 3, 5, 10):
                row[f"ex_best_{count}"] = np.expm1(
                    x.sum() - np.sort(logs.clip(min=0))[-count:].sum()
                )
        influence.append(row)
        if name in reference:
            continue
        rivals = reference.copy()
        if name.startswith("lower-"):
            for key, label in [(0, "buy_only"), (39, "time_trail")]:
                rivals[label] = Result.load(
                    FOLDER / (name.rsplit("-", 1)[0] + f"-{key}")
                )
        for alternative, ref in rivals.items():
            if list(q.nav.day) != list(ref.nav.day):
                raise ValueError("日期不匹配")
            paired = x - np.diff(np.log(np.r_[1.0, ref.nav.nav]))
            for length in (10, 20, 60):
                dist.append(
                    dict(
                        case=name,
                        reference=alternative,
                        **resampled(paired, length=length),
                    )
                )
    pd.DataFrame(dist).to_csv(
        FOLDER / "resampling.csv", index=False, encoding="utf-8-sig"
    )
    pd.DataFrame(influence).to_csv(
        FOLDER / "concentration.csv", index=False, encoding="utf-8-sig"
    )


def main(n):
    study.check_lock()
    comparisons()
    data = []
    p = panel(END)
    a = portfolio.make_inputs(p, END)
    for src in POOLS:
        x = portfolio.setup(p, a, group.registry(p, src), "standard")
        data.append(random_roles(p, x, a, n))
    d = pd.concat(data, ignore_index=True)
    d.to_parquet(FOLDER / "random.parquet", index=False)
    random_report(d).to_csv(FOLDER / "random.csv", index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--n", type=int, default=800)
    main(cli.parse_args().n)
