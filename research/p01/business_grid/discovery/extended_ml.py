"""把 2017 年起真实可得的归属和技术数据交给年度扩窗与 2021 年冻结的模型。"""

import argparse

import gc
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from . import (
    actions,
    gross,
    lagged,
    learn,
    labels,
    machine,
    panel,
    prior_features as pf,
    prior_grid as pg,
    predict,
    sweep,
)
from .common import init, table, dump, digest
from ..settings import require

CONTEXT = [s for s in machine.MARKETS if s not in ("mk_score", "mk_count")]
PERCENTILES = [
    "r1",
    "r5",
    "r20",
    "upper",
    "location",
    "low20",
    "vol5",
    "std20",
    "companions",
    "participation",
    "corr_best",
    "c_r5",
    "c_r20",
]
RELATIVE = ["r1", "r5", "r20", "vol5", "location", "amount", "std20"]
ADDED = (
    ["day_" + k for k in PERCENTILES]
    + ["theme_" + k for k in RELATIVE]
    + ["theme_size", "theme_part", "theme_share", "theme_flow", "verified_share"]
)
RAW_FEATURES = machine.features
RAW_LEARN = list(machine.LEARN)
RAW_TARGET = machine.label_frame
RAW_MARKETS = list(machine.MARKETS)
ALGORITHMS = ("warm", "locked")
YEARS = tuple(range(2022, 2027))


def expanded(a, z):
    with patch.object(machine, "LEARN", RAW_LEARN):
        raw = RAW_FEATURES(a, z)
    start = len(RAW_LEARN)
    keep = [i + start for i, s in enumerate(RAW_MARKETS) if s in CONTEXT]
    day = z.groupby("t", sort=False)
    block = z.groupby(["t", "theme"], sort=False)
    rel = z[RELATIVE] - block[RELATIVE].transform("mean")
    ranks = day[PERCENTILES].rank(pct=True)
    size = block.j.transform("size")
    total = block.amount.transform("sum")
    flow = pd.DataFrame(
        dict(
            size=np.log1p(size),
            membership=size / day.j.transform("size"),
            share=z.amount / total,
            focus=total / day.amount.transform("sum"),
            verified=block.verified.transform("mean"),
        )
    )
    extra = pd.concat([ranks, rel, flow], axis=1).to_numpy(np.float32)
    return np.column_stack([raw[:, :start], extra, raw[:, keep]]).astype(np.float32)


def target(days, values, kind):
    y, w = RAW_TARGET(days, values, kind)
    if kind == "win":
        y = (values > 1e-10).astype(float)
    return y, w


def extract(a, mode, early):
    with pg.activate() if early else lagged.alternate(a):
        book = actions.settle(a.p)
        mod = SimpleNamespace(quotes=lambda _: book, target=learn.actual)
        with (
            patch.object(learn, "COST", 0.0),
            patch.object(labels, "COST", 0.0),
            patch.object(machine, "labels", mod),
            patch.object(machine, "features", expanded),
        ):
            x, m = machine.dataset(a, mode, "all")
        require(x.shape[1] == len(RAW_LEARN) + len(ADDED) + len(CONTEXT), "特征数异常")
        require(m.t.min() >= a.begin and m.t.max() < a.stop, "跨期日期不合法")
        return x, m


def sequence(past, recent, mode):
    x, p = extract(past, mode, True)
    y, q = extract(recent, mode, False)
    dates = past.p.days[: past.stop] + recent.p.days[recent.begin : recent.stop]
    require(sorted(set(dates)) == dates, "时间轴有重叠")
    shift = past.stop - recent.begin
    late = q.copy()
    for key in ["t", "seen1", "seen3", "seen7"]:
        late[key] = late[key].astype(int) + shift
    for key in ("t", "seen1", "seen3", "seen7"):
        require(
            p[key].max() <= past.stop and late[key].min() >= past.stop, "标签越过时段"
        )
    values = np.vstack([x, y])
    return (
        SimpleNamespace(p=SimpleNamespace(days=dates)),
        values,
        pd.concat([p, late], ignore_index=True),
        q,
    )


def hash_input(x, m):
    ip = sha256()
    for mod in (__file__, machine.__file__, learn.__file__, panel.__file__):
        ip.update(Path(mod).read_bytes().replace(b"\r\n", b"\n"))
    ip.update(memoryview(x).cast("B"))
    ip.update(pd.util.hash_pandas_object(m, index=False).to_numpy().tobytes())
    return ip.hexdigest()


def locked_prediction(folder, name, x, threads):
    import lightgbm as lgb

    m = lgb.Booster(model_file=str(folder / ("2022_" + name + ".txt")))
    pred = np.empty(len(x), np.float32)
    for start in range(0, len(x), 32768):
        pred[start : start + 32768] = m.predict(
            x[start : start + 32768], num_threads=threads
        )
    return pred


def fit(past, recent, mode, threads):
    start = perf_counter()
    folder = gross.DIR / "fit_warm/all" / mode
    folder.mkdir(parents=True, exist_ok=True)
    panel0, x, m, targets = sequence(past, recent, mode)
    offset = len(m) - len(targets)
    version = hash_input(x, m)
    print("data", mode, x.shape, offset, round(perf_counter() - start, 2), flush=True)
    score = {
        k: np.full((len(targets), len(machine.OBJECTIVES)), np.nan, np.float32)
        for k in ALGORITHMS
    }
    audits = []
    importance = []
    with (
        patch.object(machine, "label_frame", target),
        patch.object(machine, "LEARN", RAW_LEARN + ADDED),
        patch.object(machine, "MARKETS", CONTEXT),
    ):
        for year in YEARS:
            for col, name in enumerate(machine.OBJECTIVES):
                ids, pred, stat, imp = machine.train(
                    panel0, x, m, folder, year, name, threads, version
                )
                require(
                    ids.min() >= offset and stat["matured"] < stat["test_start"],
                    "标签时间错位",
                )
                score["warm"][ids - offset, col] = pred
                if year == 2022:
                    pred0 = locked_prediction(folder, name, x[offset:], threads)
                    require(
                        np.allclose(pred0[ids - offset], pred, atol=1e-7, rtol=0.0),
                        "冻结窗口首年预测不一致",
                    )
                    score["locked"][:, col] = pred0
                audits.append(stat)
                importance.append(imp)
                print(
                    mode,
                    year,
                    name,
                    len(ids),
                    round(perf_counter() - start, 2),
                    flush=True,
                )
                gc.collect()
    del x, m
    table(folder / "importance.csv", pd.concat(importance, ignore_index=True))
    for kind in ALGORITHMS:
        fitdir = gross.DIR / ("fit_" + kind)
        dest = fitdir / "all" / mode
        log = pd.DataFrame(audits)
        if kind == "locked":
            log = log[log.year == 2022].copy()
            log["applied_until"] = recent.p.days[recent.stop - 1]
        require(np.isfinite(score[kind]).all(), "缺少预测值")
        table(dest / "audits.csv", log)
        output = targets[[c for c in targets if not c.startswith(("y", "seen"))]].copy()
        output[list(machine.OBJECTIVES)] = score[kind]
        table(dest / "predictions.parquet", output)
        dump(
            dest / "status.json",
            dict(
                source=version,
                models=len(log),
                latest=log.matured.max(),
                sha256=digest(dest / "predictions.parquet"),
            ),
        )
        with (
            lagged.alternate(recent),
            patch.object(machine, "DIR", fitdir),
            patch.object(sweep, "ROOT", gross.DIR),
        ):
            predict.create(
                recent, mode, "all", kind, models=len(log), earliest="20220104"
            )


def main():
    c = argparse.ArgumentParser()
    c.add_argument(
        "--modes",
        nargs="+",
        choices=pf.ELIGIBLE,
        default=["priority", "backed", "agree", "clear"],
    )
    c.add_argument("--threads", type=int, default=5)
    opt = c.parse_args()
    init()
    past = pf.assets()
    recent = panel.assets()
    for mode in opt.modes:
        fit(past, recent, mode, opt.threads)
        gc.collect()
