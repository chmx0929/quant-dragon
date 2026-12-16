"""按池、买点、卖点对齐。用前段选出的家族代表衡量后续收益及多次比较的影响。"""

import argparse
from time import perf_counter

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits
from research.p01.roles import selection_risk

from . import by_strategy as ds, design, events, kernel, replay, summarize
from .attribution import CORE
from .settings import OUT, check, require

ROOT = OUT / "stability"
HORIZONS = {"train": "later", "balanced": "2026", "full": "full"}
KEYS = list(summarize.KEYS)
DIMS = list(summarize.DIMS)


def families(x, b, s, stage):
    if stage == "cross":
        d = pd.read_parquet(ds.LAYERS / x.mode / "families.parquet")
    else:
        folder = ds.LAYERS / ("inspection_" + x.mode)
        rows, table = ds.read_part(folder / "default.npz")
        meta = dict(stocks=1, total=rows[0]["total"], counts=rows[0]["counts"])
        groups, stock = summarize.unpack(table, rows, meta, b, s)
        d, _, _, _ = summarize.checked(x, groups, stock, b, s)
        folder = ROOT / stage / x.mode
        folder.mkdir(exist_ok=True, parents=True)
        d.to_parquet(folder / "families.parquet", index=False)
    require(
        len(d[d.choice == "full"]) == np.prod(ds.DIMS)
        and not d.duplicated(KEYS + ["choice"]).any(),
        "家族集合异常",
    )
    return d


def run(a, x, material, b, s, k, cut):
    data, paths = summarize.evaluate(
        x, *summarize.parameters(material, b, s), daily=True
    )
    years = slice(cut - a.begin, None)
    nav = np.empty((len(paths), paths[:, years].shape[1] + 1))
    nav[:, 1:] = paths[:, years]
    nav[:, 0] = paths[:, cut - a.begin - 1] if cut > a.begin else 1.0
    closing = np.diff(np.log(nav), axis=1)
    stats = pd.DataFrame(data, columns=kernel.FIELDS)
    stats["growth"] = nav[:, -1] / nav[:, 0]
    stats["maxdd"] = (1.0 - nav / np.maximum.accumulate(nav, axis=1)).max(axis=1)
    stats["count"] = stats.n - (
        stats.n_train
        if k == "train"
        else stats.n_train + stats.n25
        if k == "balanced"
        else 0
    )
    return stats, closing


def check_max(raw, lengths, trials, meta):
    """以无相对优势为中心，复现项目的成组重采样。在同一批日期上对所有策略取最大值。"""
    observed = raw.sum(axis=1)
    best = observed.max()
    unique, _, _ = kernel.unique_rows([np.ascontiguousarray(raw)])
    rows = []
    with threadpool_limits(limits=3, user_api="blas"):
        for block in lengths:
            w = selection_risk.weights(raw.shape[1], block, trials)
            require((w.sum(axis=1) == 0).all(), "重采样日历错误")
            peaks = np.full(trials, -np.inf)
            for offset in range(0, len(unique), 1024):
                z = unique[offset : offset + 1024]
                np.maximum(peaks, (w @ z.T).max(axis=1), out=peaks)
            rows.append(
                dict(
                    **meta,
                    trials=trials,
                    seed=selection_risk.SEED + block,
                    days=raw.shape[1],
                    block=block,
                    rows=len(raw),
                    paths=len(unique),
                    best_ratio=np.exp(best),
                    center_q95=np.exp(np.quantile(peaks, 0.95)),
                    exceed=(int((peaks >= best - 1e-10).sum()) + 1) / (trials + 1),
                )
            )
    return rows


def summary(frame, metric, mode, k, baseline):
    q = frame[metric]
    enough = (frame.target_n >= 10) & (frame[baseline + "_n"] >= 10)
    return dict(
        mode=mode,
        choice=k,
        window=HORIZONS[k],
        comparison=baseline,
        families=len(frame),
        ahead=int((q > 1.0 + 1.0e-10).sum()),
        fraction=float((q > 1.0 + 1.0e-10).mean()),
        ratio_median=q.median(),
        ratio_q25=q.quantile(0.25),
        ratio_q75=q.quantile(0.75),
        growth_median=frame.target_growth.median(),
        positive=(frame.target_growth > 1.0 + 1.0e-10).mean(),
        enough=int(enough.sum()),
        enough_ratio=(q[enough] > 1.0 + 1.0e-10).mean(),
        strict=(
            (q > 1.0 + 1.0e-10) & (frame.target_dd <= frame[baseline + "_dd"] + 1.0e-12)
        ).mean(),
    )


def compare(a, mode, k, b, s, tapes, learned, stage, trials):
    base = learned["online"]
    target = learned[mode]
    columns = KEYS + DIMS + ["equity", "train", "screen", "n", "w"]
    joint = target[target.choice == k][columns].merge(
        base[base.choice == k][columns],
        on=KEYS,
        suffixes=("", "_ctrl"),
        validate="one_to_one",
    )
    ctrl = joint[[c + "_ctrl" for c in DIMS]].copy()
    ctrl.columns = DIMS
    cut = {"full": a.begin, "train": a.cuts[0] + 1, "balanced": a.cuts[1] + 1}[k]
    observed, logs = run(a, tapes[mode], joint, b, s, k, cut)
    full = joint.equity / (
        joint.train if k == "train" else joint.screen if k == "balanced" else 1.0
    )
    require(np.allclose(observed.growth, full, atol=1.0e-9, rtol=0), "后段持仓归属错误")
    for key, col in (("growth", "growth"), ("dd", "maxdd"), ("n", "count")):
        joint["target_" + key] = observed[col]
    rows = []
    diagnostics = []
    for name, points in (("paired", joint), ("retrained", ctrl)):
        result, opposite = run(a, tapes["online"], points, b, s, k, cut)
        if name == "retrained":
            require(
                np.allclose(result.equity, joint.equity_ctrl, atol=1.0e-9, rtol=0),
                "线上家族重算错误",
            )
        for key, col in (("growth", "growth"), ("dd", "maxdd"), ("n", "count")):
            joint[name + "_" + key] = result[col]
        ratio = name + "_ratio"
        joint[ratio] = observed.growth / result.growth
        rows.append(summary(joint, ratio, mode, k, name))
        if k != "full" and trials:
            diagnostics.extend(
                check_max(
                    logs - opposite,
                    (10, 20, 40),
                    trials,
                    dict(mode=mode, choice=k, window=HORIZONS[k], comparison=name),
                )
            )
        del opposite
    path = ROOT / stage / mode
    path.mkdir(exist_ok=True, parents=True)
    joint.to_parquet(path / (k + ".parquet"), index=False)
    return rows, diagnostics


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=("grid", "cross"))
    ap.add_argument("--trials", type=int, default=4095)
    opt = ap.parse_args()
    check()
    start = perf_counter()
    a = events.assets()
    events.with_book(a, "base")
    tapes = {m: events.tape(a, m, stock=True) for m in CORE}
    b, s = design.grid("strategy")
    learned = {m: families(x, b, s, opt.stage) for m, x in tapes.items()}
    totals, bootstrap = [], []
    root = ROOT / opt.stage
    for m in CORE[1:]:
        for k in HORIZONS:
            rows, diagnostics = compare(
                a, m, k, b, s, tapes, learned, opt.stage, opt.trials
            )
            totals.extend(rows)
            bootstrap.extend(diagnostics)
            print(
                m,
                k,
                rows[0]["families"],
                round(rows[0]["fraction"], 4),
                round(rows[1]["fraction"], 4),
                round(perf_counter() - start, 1),
                flush=True,
            )
    replay.persist(root, "family_comparison", pd.DataFrame(totals))
    if bootstrap:
        replay.persist(root, "block_max", pd.DataFrame(bootstrap))


if __name__ == "__main__":
    main()
