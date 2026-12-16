"""用切断的标签和特征重新拟合；只读取历史缓存参数，不载入旧的树模型。"""

import argparse
import gc
import json
from time import perf_counter

import numpy as np
import pandas as pd

from . import extended_ml as ml, gross, machine, panel, prior_features as pf
from .common import init, dump, table, digest
from ..settings import require


def targets(day, profit, which):
    cap = np.minimum(16, np.maximum(-12, profit))
    unique, counts = np.unique(day, return_counts=True)
    ix = np.searchsorted(unique, day)
    weights = 1 / np.sqrt(counts[ix].clip(min=30))
    values = cap
    if which == "win":
        values = (profit > 1.0e-10).astype(float)
    elif which == "avoid":
        values = (profit >= -3.5).astype(float)
    elif which == "robust":
        values = np.maximum(
            -10,
            np.minimum(
                8, profit * np.where(profit < 0, np.float32(1.5), np.float32(1.0))
            ),
        )
    elif which == "neutral":
        # pandas 对单精度收益使用分组 Kahan 累加。保持完全相同的精度。
        avg = pd.Series(cap).groupby(ix).mean().to_numpy()
        values = cap - avg[ix]
    return values, weights / np.mean(weights)


def prior_rows(dates, table0, year, h, name):
    cutoff = int(np.searchsorted(dates, str(year) + "0101")) - machine.GAP
    stop = int(np.searchsorted(table0.t.to_numpy(), cutoff))
    end = table0.iloc[:stop]
    valid = (end["seen" + str(h)] < cutoff) & np.isfinite(end["y" + str(h)])
    if name == "recent":
        valid &= end.t >= cutoff + machine.GAP - 380
    return np.flatnonzero(valid), cutoff


def prediction(a, x, m, row, mode, source, current, frozen, offset, threads):
    import lightgbm as lgb

    name = row.objective
    year = int(row.year)
    dates = np.asarray(a.p.days, dtype=str)
    spot = source / f"{year}_{name}.json"
    declared = json.loads(spot.read_bytes())
    require(
        row.sha256 == declared["sha256"] == digest(spot.with_suffix(".txt")),
        "模型归档与哈希不符",
    )
    h, kind, rounds, *_ = machine.OBJECTIVES[name]
    idx, cutoff = prior_rows(dates, m, year, h, name)
    hist = m.iloc[idx]
    d = hist.t.to_numpy()
    y = hist["y" + str(h)].to_numpy()
    known = hist["seen" + str(h)].to_numpy()
    require(
        len(idx) == row.train
        and np.all(known < cutoff)
        and np.all(known > d)
        and np.all(d < cutoff)
        and row.matured == dates[known.max()],
        "重建标签跨期或数量变化",
    )
    target, weights = targets(d, y, kind)
    x0, w0 = ml.target(d, y, kind)
    require(
        np.array_equal(x0, target)
        and np.allclose(w0, weights, rtol=1.0e-13, atol=1.0e-14),
        "目标或权重不一致",
    )
    features = ml.RAW_LEARN + ml.ADDED + ml.CONTEXT
    require(
        x.shape[1] == len(features)
        and not set(features).intersection(m.filter(regex="^(y|seen)").columns),
        "特征包含标签",
    )
    ds = lgb.Dataset(x[idx], label=target, weight=weights, feature_name=features)
    params = declared["params"].copy()
    params["num_threads"] = threads
    rebuilt = lgb.train(params, ds, num_boost_round=rounds)
    del ds, hist
    mask = np.flatnonzero(np.char.startswith(dates[m.t.to_numpy()[offset:]], str(year)))
    require(
        len(mask) == row.test
        and dates[m.t.to_numpy()[offset + mask[0]]] == row.test_start,
        "预测年份错位",
    )
    high = 0.0
    total = 0
    for matrix, base in (
        (mask, current),
        (np.arange(len(frozen)), frozen) if year == 2022 else (np.zeros(0, int), None),
    ):
        for start in range(0, len(matrix), 32768):
            at = matrix[start : start + 32768]
            pred = rebuilt.predict(x[offset + at], num_threads=threads).astype(
                np.float32
            )
            ref = base[name].to_numpy()[at]
            high = max(high, float(np.max(np.abs(pred - ref))))
            require(np.array_equal(pred, ref), "截断后重新拟合与归档预测不一致")
            total += len(pred)
    return dict(
        mode=mode,
        model=name,
        year=year,
        start=dates[d.min()],
        last=dates[d.max()],
        last_label=dates[known.max()],
        gap=int(cutoff + machine.GAP - 1 - known.max()),
        test_start=row.test_start,
        training=len(idx),
        count=total,
        difference=high,
        base=row.sha256,
    )


def load(mode, kind):
    folder = gross.DIR / ("fit_" + kind) / "all" / mode
    status = json.loads((folder / "status.json").read_bytes())
    require(status["sha256"] == digest(folder / "predictions.parquet"), "预测表变化")
    return pd.read_parquet(folder / "predictions.parquet")


def run(mode, threads):
    start = perf_counter()
    area = gross.DIR / "refit"
    source = gross.DIR / "fit_warm/all" / mode
    trials = pd.read_csv(
        source / "audits.csv", dtype={"matured": str, "test_start": str}
    )
    a, x, m, q = ml.sequence(pf.assets(), panel.assets(), mode)
    require(m.t.is_monotonic_increasing, "标签乱序")
    offset = len(m) - len(q)
    rows = []
    current = load(mode, "warm")
    frozen = load(mode, "locked")
    for arr in (current, frozen):
        require(
            np.array_equal(arr[["t", "j", "theme"]], q[["t", "j", "theme"]]),
            "逐股输入不一致",
        )
    print("begin", mode, x.shape, offset, flush=True)
    for row in trials.itertuples():
        report = prediction(
            a, x, m, row, mode, source, current, frozen, offset, threads
        )
        rows.append(report)
        table(area / (mode + ".csv"), pd.DataFrame(rows))
        gc.collect()
        print(
            "verified",
            mode,
            row.year,
            row.objective,
            report["count"],
            round(perf_counter() - start, 1),
            flush=True,
        )
    dump(
        area / (mode + ".json"),
        dict(
            tests=len(rows),
            predictions=sum(z["count"] for z in rows),
            min_gap=min(z["gap"] for z in rows),
            checksum=digest(area / (mode + ".csv")),
        ),
    )


def main():
    c = argparse.ArgumentParser()
    c.add_argument(
        "--modes", nargs="+", default=["priority", "backed", "agree", "clear"]
    )
    c.add_argument("--threads", type=int, default=6)
    opt = c.parse_args()
    init()
    for mode in opt.modes:
        run(mode, opt.threads)
        gc.collect()


if __name__ == "__main__":
    main()
