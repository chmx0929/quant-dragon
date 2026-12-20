"""对同步分块、规格筛选和非独立性的检查。仅用于描述既有历史，不能替代新样本。"""

from __future__ import annotations
import hashlib
import numpy as np
import pandas as pd
from .engine import simulate
from .census import curves, max_test
from .nested import fixed
from .revisit import sequence, full_book
from .validation import COLD, persist, ASSUME
from .sensitivity import local


def loss(dlog):
    growth = np.cumsum(dlog, axis=1)
    peak = np.maximum.accumulate(np.maximum(0.0, growth), axis=1)
    return -np.expm1((growth - peak).min(axis=1))


def resample(f, v, block=60, trials=5000):
    """定长循环区块，两个账户使用同一组抽样日期。在模拟净值上重采样，不重放委托。"""
    assert f.index.equals(v.index)
    n = len(f)
    rng = np.random.default_rng(20261219 + block + int(f.index[0]))
    a, b = [np.diff(np.log(np.r_[1.0, k.nav.to_numpy()])) for k in (f, v)]
    fills = [t[["win", "sold"]].to_numpy() for t in (f, v)]
    rows = []
    for start in range(0, trials, 128):
        size = min(trials - start, 128)
        loc = rng.integers(0, n, size=(size, int(np.ceil(n / block))))
        index = (loc[:, :, None] + np.arange(block)).reshape(size, -1)[:, :n] % n
        d = a[index].sum(axis=1) - b[index].sum(axis=1)
        dd = loss(a[index]) - loss(b[index])
        w1, n1 = fills[0][index].sum(axis=1).T
        w0, n0 = fills[1][index].sum(axis=1).T
        rate = w1 / np.maximum(1, n1) - w0 / np.maximum(1, n0)
        score = (
            d * 242 / n
            + 0.65 * ((w1 + 5) / (n1 + 10) - (w0 + 5) / (n0 + 10))
            - 0.8 * dd
        )
        rows.append(np.column_stack([d, dd, rate, score]))
    sample = np.concatenate(rows, axis=0)
    result = {}
    for c, key in enumerate(["log", "dd", "win", "score"]):
        result[f"{key}_lo"], result[f"{key}_mid"], result[f"{key}_hi"] = np.quantile(
            sample[:, c], [0.025, 0.50, 0.975]
        )
        result[f"{key}_better"] = np.mean(
            (sample[:, c] if c != 1 else -sample[:, c]) > 1e-10
        )
    return dict(block=block, trials=trials, edge=(a - b).sum(), **result)


def bootstrap():
    records = []
    for early in (False, True):
        b = full_book(early)
        for lo, period in COLD.items():
            if early != (lo < 20170101):
                continue
            for mode in ASSUME:
                base = simulate(b.x, b.base, start=lo, mode=mode)
                plan = b.plan(fixed()["L50H"])
                f = simulate(b.x, plan, start=lo, mode=mode)
                for k in (20, 60, 120):
                    records.append(
                        dict(period=period, mode=mode, **resample(f, base, k))
                    )
            print("重采样", period, flush=True)
    persist("uncertainty", records)


def selection():
    # 此处只量化第二轮测试集合自身的选择偏差。第一轮与历史版本的人工选择另有影响。
    b = full_book()
    plans = [s for _, s in sequence(b)]
    plans.extend(local(b)[1][1:])
    plans.extend(fixed().values())
    focus = len(plans) - len(fixed()) + list(fixed()).index("L50H")
    report = []
    for start in (20170101, 20200101):
        lo = b.x.days.searchsorted(start)
        days = b.x.days[lo:]
        n = len(days)
        idx = np.minimum(np.arange(19, n + 19, 20), n - 1)
        aggregates = np.empty((len(plans), len(idx)))
        paths = []
        for i in range(0, len(plans), 384):
            p = np.stack([b.plan(s)[lo:] for s in plans[i : i + 384]])
            nav = curves(days, b.x.bars, p)
            assert np.isfinite(nav).all() and np.min(nav) > 0
            paths.extend(hashlib.sha256(a).hexdigest() for a in nav)
            avg = np.log(nav[:, :, idx]).mean(axis=1)
            aggregates[i : i + len(p)] = np.diff(avg, axis=1, prepend=0)
        unique = np.flatnonzero(~pd.Series(paths).duplicated())
        target = paths.index(paths[focus])
        assert target in unique
        trace = aggregates[unique] - aggregates[:1]
        print("检验", start, len(plans), len(unique), flush=True)
        for k in (20, 60, 120):
            result, prob = max_test(trace, n, k)
            report.append(
                dict(
                    start=start,
                    rows=len(plans),
                    distinct=len(unique),
                    candidate=aggregates[focus].sum() - aggregates[0].sum(),
                    candidate_p=prob[np.searchsorted(unique, target)],
                    **result,
                )
            )
            print(k, report[-1]["candidate_p"], flush=True)
    persist("followup_max", report)


if __name__ == "__main__":
    bootstrap()
    selection()
