"""对所有开发配置去重并比较。统计检验不使用 2024 年及以后收益。"""

from __future__ import annotations
import hashlib
import numpy as np
import pandas as pd
from numba import njit, prange
from .switching import LabBook
from .development import read_screen, load, CUTOFF, CACHE, js
from .panel import OUT
from .engine import run

BATCHES = ("screen", "refine", "learning", "cross", "pairs", "annual")


@njit(cache=True, parallel=True)
def curves(days, quotes, plans):
    rows = np.zeros((len(plans), 2, len(days)))
    for i in prange(len(plans)):
        for mode in range(2):
            f = run(days, quotes, plans[i], 0, len(days), mode, 0.0, True)[-1]
            for t in range(len(days)):
                rows[i, mode, t] = f[t, 0]
    return rows


def paired(tag, b):
    df, rows = read_screen(tag)
    expected = df[["nav", "dnav"]].to_numpy()
    paths = []
    agg = np.empty((len(df), (b.n + 19) // 20))
    assert b.x.days[-1] < CUTOFF
    for start in range(0, len(df), 384):
        plans = np.stack([b.plan(s) for s in rows[start : start + 384]])
        nav = curves(b.x.days, b.x.bars, plans)
        assert (nav > 0).all() and np.isfinite(nav).all()
        end = start + len(nav)
        np.testing.assert_allclose(
            nav[:, :, -1], expected[start:end], atol=2e-11, rtol=0
        )
        paths.extend(hashlib.sha256(a).hexdigest() for a in nav)
        # 每 20 日记录主估价与日线不利估价平均的对数收益，最后一组可短于 20 日。
        values = np.log(
            nav[:, :, np.minimum(np.arange(19, b.n + 19, 20), b.n - 1)]
        ).mean(axis=1)
        agg[start:end] = np.diff(values, axis=1, prepend=0)
    df["hash"] = paths
    df["batch"] = tag
    df["id"] = tag + "-" + df.i.astype(str)
    df["rule"] = [js(s) for s in rows]
    return df, agg - agg[:1]


def max_test(diff, n, block, rep=3999):
    """零均值的分块乘子检验。每次给同一时间块所有策略同一符号，记录全体最大值。"""
    assert block % 20 == 0
    X = np.add.reduceat(diff, np.arange(0, diff.shape[1], block // 20), axis=1)
    length = np.minimum(block, n - np.arange(0, n, block))
    total = X.sum(axis=1)
    centered = X - total[:, None] * (length / n)
    rng = np.random.default_rng(20261219 + block)
    multiplier = rng.choice([-1.0, 1.0], (len(length), rep))
    daily_max = np.zeros(rep)
    for start in range(0, len(X), 1024):
        out = centered[start : start + 1024] @ multiplier
        daily_max = np.maximum(daily_max, out.max(axis=0))
    prob = (1 + rep - np.searchsorted(np.sort(daily_max), total - 1e-13)) / (rep + 1)
    return dict(
        block=block,
        rep=rep,
        times=len(length),
        observed=total.max(),
        q50=np.median(daily_max),
        q95=np.percentile(daily_max, 95),
        p=prob.min(),
    ), prob


def collect():
    b = LabBook(load().section(20170101, CUTOFF))
    tables = []
    traces = []
    for tag in BATCHES:
        tab, diff = paired(tag, b)
        tables.append(tab)
        traces.append(diff)
        print(tag, len(tab), tab["hash"].nunique(), flush=True)
    d = pd.concat(tables, ignore_index=True)
    paths = np.concatenate(traces, axis=0)
    ok = d.eligible & (d.positive >= 2)
    d["passed"] = ok
    d["logedge"] = paths.sum(axis=1)
    d["rank_dev"] = d.dev.rank(ascending=False, method="min").astype(int)
    fresh = ~d["hash"].duplicated()
    uni = d[fresh]
    print(
        len(d),
        "配置",
        len(uni),
        "净值路径",
        sum(ok),
        "入围",
        d.loc[ok, "hash"].nunique(),
        "入围路径",
    )
    stats = []
    for k in (20, 60, 120):
        summary, p = max_test(paths[fresh], b.n, k)
        d[f"p{k}"] = d["hash"].map(dict(zip(uni["hash"], p)))
        stats.append(summary)
        print(summary, flush=True)
    OUT.mkdir(exist_ok=True)
    pd.DataFrame(stats).to_csv(
        OUT / "developer_max.csv", index=False, float_format="%.10g"
    )
    d.to_csv(CACHE / "census.csv", index=False)
    np.save(CACHE / "difference.npy", paths)
    idx = []
    for name, g in [*d.groupby("batch", sort=False), ("all", d)]:
        h = g[g.passed]
        best = h.loc[h.dev.idxmax()] if len(h) else g.iloc[0]
        idx.append(
            dict(
                batch=name,
                rows=len(g),
                paths=g["hash"].nunique(),
                passed=len(h),
                unique_passed=h["hash"].nunique(),
                best=best.id,
                dev=best.dev,
                best_rule=best.rule,
            )
        )
    pd.DataFrame(idx).to_csv(OUT / "search.csv", index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    collect()
