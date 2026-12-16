"""扩展窗口模型。逐年预测，拟合日、标签成熟日、特征来源均可追溯。"""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from time import perf_counter
import gc
import numpy as np
import pandas as pd
from ..settings import require
from . import panel, labels
from .common import ROOT, init, table, dump, digest

DIR = ROOT / "learning"
OBJECTIVES = {
    "fast": (1, "target", 80, 15, 91),
    "swing": (3, "target", 112, 23, 89),
    "patient": (7, "target", 96, 15, 61),
    "chance": (3, "win", 112, 15, 51),
    "excess": (3, "neutral", 90, 23, 73),
    "downside": (3, "avoid", 90, 15, 67),
    "balanced": (3, "robust", 80, 11, 41),
    "recent": (3, "neutral", 104, 15, 29),
}
YEARS = (2023, 2024, 2025, 2026)
GAP = 5
LEARN = (
    ["c_" + n for n in panel.CONCEPT]
    + panel.TECH
    + panel.GROUP
    + panel.EXTRA
    + [
        "rs1",
        "rs5",
        "rs20",
        "c_width",
        "trading",
        "mv_amount",
        "role0",
        "role1",
        "role2",
        "role3",
    ]
)
MARKETS = ["mk_" + m for m in panel.MARKET]


def features(a, z):
    z = z.copy()
    z["rs1"] = z.r1 - z.c_r1
    z["rs5"] = z.r5 - z.c_r5
    z["rs20"] = z.r20 - z.c_r20
    z["c_width"] = z.c_ma20 - z.c_ma5
    z["trading"] = z.vol5 * z.location
    z["mv_amount"] = z.amount / z.mv
    for key in range(4):
        z["role" + str(key)] = (z.role & (1 << key)) > 0
    x = z[LEARN].to_numpy(np.float32)
    context = a.market[panel.MARKET].to_numpy(np.float32)[z.t.to_numpy() - a.begin]
    return np.concatenate((x, context), axis=1)


def dataset(a, mode, scope):
    q = labels.quotes(a.p)
    rows = []
    x = []
    for block in panel.slices(a, mode, scope):
        z = block[
            (block.amount >= 0.30) & (block.price >= 2.0) & (block.mv > 0)
        ].reset_index(drop=True)
        if not len(z):
            continue
        x.append(features(a, z))
        meta = z[
            [
                "t",
                "j",
                "theme",
                "age",
                "strong",
                "weak",
                "clear",
                "verified",
                "amount",
                "r1",
                "c_r1",
                "c_r5",
                "c_ma20",
                "companions",
                "participation",
                "corr_best",
            ]
        ].copy()
        t = z.t.to_numpy(int)
        j = z.j.to_numpy(int)
        for h in (1, 3, 7):
            y, seen, executed = labels.target(a.p, q, t, j, h, 300)
            meta["y" + str(h)] = y.astype(np.float32)
            meta["seen" + str(h)] = seen.astype(np.int16)
        rows.append(meta)
    values = pd.concat(rows, ignore_index=True)
    data = np.ascontiguousarray(np.vstack(x))
    del x
    require(not np.isinf(data).any() and len(data) == len(values), "模型特征无效")
    return data, values


def label_frame(days, gross, kind):
    clipped = np.clip(gross, -12, 16)
    base = pd.DataFrame(dict(t=days, y=clipped))
    groups = base.groupby("t", sort=False)
    if kind == "win":
        target = (gross > 1.0).astype(float)
    elif kind == "neutral":
        target = clipped - groups.y.transform("mean").to_numpy()
    elif kind == "avoid":
        target = (gross >= -3.5).astype(float)
    elif kind == "robust":
        target = np.where(
            gross >= 0, np.minimum(8, gross), np.maximum(-10, gross * 1.5)
        )
    else:
        target = clipped
    weights = 1.0 / np.sqrt(np.maximum(30, groups.y.transform("size").to_numpy()))
    return target, weights / weights.mean()


def split(p, meta, year, h, recent=False):
    dates = np.array(p.days)
    test = int(np.searchsorted(dates, str(year) + "0101"))
    end = int(np.searchsorted(dates, str(year + 1) + "0101"))
    t = meta.t.to_numpy()
    train = (
        (meta[f"seen{h}"].to_numpy() < test - GAP)
        & meta[f"y{h}"].notna().to_numpy()
        & (t < test - GAP)
    )
    if recent:
        train &= t >= test - 380
    valid = (t >= test) & (t < end)
    require(train.any() and valid.any() and not np.any(train & valid), "时序切分错误")
    return np.flatnonzero(train), np.flatnonzero(valid)


def train(a, x, meta, folder, year, objective, threads, version):
    import lightgbm as lgb

    h, kind, rounds, leaves, seed = OBJECTIVES[objective]
    tr, test = split(a.p, meta, year, h, objective == "recent")
    days = meta.t.to_numpy()
    hi = int(meta[f"seen{h}"].to_numpy()[tr].max())
    require(hi < days[test].min() - GAP, "训练标签穿越")
    target, weight = label_frame(days[tr], meta[f"y{h}"].to_numpy()[tr], kind)
    parameters = dict(
        objective="binary" if kind in ("win", "avoid") else "regression",
        metric="None",
        num_threads=threads,
        seed=seed,
        learning_rate=0.047,
        num_leaves=leaves,
        max_depth=6,
        min_data_in_leaf=380,
        max_bin=63,
        feature_fraction=0.76,
        bagging_fraction=0.79,
        bagging_freq=1,
        lambda_l2=16.0,
        verbosity=-1,
        deterministic=True,
        force_col_wise=True,
    )
    model_path = folder / (str(year) + "_" + objective + ".txt")
    meta_path = model_path.with_suffix(".json")
    if meta_path.is_file():
        data = json.loads(meta_path.read_bytes())
        require(
            data["version"] == version and digest(model_path) == data["sha256"],
            "模型缓存变更",
        )
        model = lgb.Booster(model_file=str(model_path))
    else:
        ds = lgb.Dataset(
            x[tr], label=target, weight=weight, feature_name=LEARN + MARKETS
        )
        model = lgb.train(parameters, ds, num_boost_round=rounds)
        del ds
        model.save_model(str(model_path))
        data = dict(
            version=version,
            objective=objective,
            algorithm=lgb.__version__,
            rounds=rounds,
            year=year,
            train=len(tr),
            test=len(test),
            first=a.p.days[days[tr].min()],
            last=a.p.days[days[tr].max()],
            matured=a.p.days[hi],
            test_start=a.p.days[days[test].min()],
            test_end=a.p.days[days[test].max()],
            params=parameters,
            sha256=digest(model_path),
        )
        dump(meta_path, data)
    pred = np.empty(len(test), np.float32)
    for start in range(0, len(test), 65536):
        sub = test[start : start + 65536]
        pred[start : start + len(sub)] = model.predict(x[sub], num_threads=threads)
    require(np.isfinite(pred).all(), "模型预测无效")
    importance = model.feature_importance(importance_type="gain")
    gains = pd.DataFrame(
        dict(
            feature=LEARN + MARKETS,
            gain=importance / (importance.sum() + 1.0e-9),
            model=objective,
            year=year,
        )
    )
    return (
        test,
        pred,
        {k: v for k, v in data.items() if k not in ("version", "params")},
        gains,
    )


def run(a, mode, scope, opt):
    start = perf_counter()
    folder = DIR / scope / mode
    folder.mkdir(parents=True, exist_ok=True)
    x, meta = dataset(a, mode, scope)
    hh = sha256()
    for f in (__file__, panel.__file__, labels.__file__):
        hh.update(Path(f).read_bytes().replace(b"\r\n", b"\n"))
    hh.update(memoryview(x).cast("B"))
    hh.update(pd.util.hash_pandas_object(meta, index=False).to_numpy().tobytes())
    version = hh.hexdigest()
    print("start", mode, scope, x.shape, round(perf_counter() - start, 2), flush=True)
    audits = []
    gains = []
    score = np.full((len(meta), len(opt.objectives)), np.nan, np.float32)
    for year in opt.years:
        for k, objective in enumerate(opt.objectives):
            idx, pred, stat, imp = train(
                a, x, meta, folder, year, objective, opt.threads, version
            )
            score[idx, k] = pred
            audits.append(stat)
            gains.append(imp)
            print(
                mode,
                year,
                objective,
                len(idx),
                round(perf_counter() - start, 1),
                flush=True,
            )
            gc.collect()
    if tuple(opt.years) != YEARS or tuple(opt.objectives) != tuple(OBJECTIVES):
        return
    table(folder / "audits.csv", pd.DataFrame(audits))
    table(folder / "importance.csv", pd.concat(gains, ignore_index=True))
    keep = np.isfinite(score[:, 0])
    require(np.isfinite(score[keep]).all(), "预测不完整")
    # 选择端绝不保存标签，标签只在训练时计算。
    out = meta.loc[
        keep, [c for c in meta if not c.startswith(("y", "seen"))]
    ].reset_index(drop=True)
    out[list(opt.objectives)] = score[keep]
    table(folder / "predictions.parquet", out)
    dump(
        folder / "status.json",
        dict(
            mode=mode,
            scope=scope,
            data_version=version,
            models=len(audits),
            rows=len(out),
            sha256=digest(folder / "predictions.parquet"),
            seconds=perf_counter() - start,
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--modes", nargs="+", choices=panel.MODES, default=["priority", "dynamic"]
    )
    cli.add_argument(
        "--pool", default="all", choices=["pool", "all", "repaired", "repaired_pct"]
    )
    cli.add_argument("--threads", type=int, default=3)
    cli.add_argument("--years", type=int, nargs="+", choices=YEARS, default=list(YEARS))
    cli.add_argument(
        "--objectives", nargs="+", choices=OBJECTIVES, default=list(OBJECTIVES)
    )
    opt = cli.parse_args()
    init()
    a = panel.assets()
    for mode in opt.modes:
        run(a, mode, opt.pool, opt)


if __name__ == "__main__":
    main()
