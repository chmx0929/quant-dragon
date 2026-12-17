"""年度向前训练。参数固定，所有标签严格先于该年度，未成熟标签不能参与任何目标变换。"""

from __future__ import annotations

import argparse
import gc
import time
from pathlib import Path

import numpy as np

from engine.a21337_factors import COLUMNS
from . import execution as ex
from .data import OUT, DEV, END, tape, read, put, digest
from .factors import get

# cap in basis points, holding time, target kind, seed. Labels are simulated trades, never closing ranks.
TASKS = {
    "net1": (0, 1, "net", 17),
    "win1": (0, 1, "win", 113),
    "net3": (0, 3, "net", 79),
    "win3": (0, 3, "win", 893),
    "dip1": (-160, 1, "net", 53),
    "dip3": (-160, 3, "win", 97),
    "high1": (180, 1, "net", 223),
    "high4": (180, 4, "net", 293),
    "risk3": (0, 3, "tail", 131),
    "open1": (0, 1, "open", 617),
    "open3": (0, 3, "open", 911),
    "net6": (0, 6, "net", 301),
}
MODEL = OUT / "continuous/learn"
EMBARGO = 10
START = 80


def eligible(a):
    return (
        a.eligible
        & (a.features[:, :, 8] >= 1.5)
        & (a.features[:, :, 7] > 0)
        & (a.cap > 0)
        & (a.ceil < 9999900)
        & (np.abs(a.features[:, :, 0]) <= 10.6)
        & np.isfinite(a.features[:, :, 4])
        & np.isfinite(a.features[:, :, 9])
    )


def forecast_day(a, year, s):
    return str(a.days[s]) if s < a.n else str(year) + "0101"


def bounds(a, year):
    # A future release can use the sealed history through 2026-12-04 only. The
    # remaining 19 scheduled sessions exceed the ten-session historical embargo.
    if year == 2027:
        assert a.days[-1] == END
        return a.n, a.n, a.n
    stop = int(a.days.searchsorted(str(year) + "0101"))
    limit = int(a.days.searchsorted(str(year + 1) + "0101"))
    # The short-history stress starts in 2018. Keep the longer minimum for the main campaign.
    minimum = 140 if year == 2018 else 200
    assert limit > stop and stop > START + minimum
    return stop - EMBARGO, stop, limit


def train_target(a, valid, cut, task):
    cap, hold, target, _ = TASKS[task]
    q = ex.quotes(a)
    # Cut quote arrays before even looking for exits. No access to validation-year prices.
    short = ex.Quotes(*[row[:cut] for row in q[:-1]], min(q.exact, cut))
    r, matured = ex.forward(short, valid[:cut], cap, hold, ex.OPEN if target == "open" else ex.DAY)
    ok = np.isfinite(r) & (matured > 0) & (matured < cut)
    ok[:START] = False
    assert (matured[ok] < cut).all()
    # Wins count only strictly positive after tick rounding, prior to fees.
    if target == "win":
        out = (r > 1.0e-6).astype(np.float32)
    elif target == "tail":
        out = (r < -4.0).astype(np.float32)
    else:
        y = np.where(ok, np.clip(r, -15, 15), 0.0)
        mean = y.sum(axis=1) / np.maximum(1, ok.sum(axis=1))
        out = (y - 0.85 * mean[:, None]).astype(np.float32)
    i, j = np.nonzero(ok)
    return i, j, out[i, j], int(matured[ok].max())


def source_hash():
    return {f.name: digest(f) for f in (Path(__file__), Path(ex.__file__))}


def train(a, year, name, x, valid, nt=10):
    import lightgbm as lgb

    cap, hold, kind, seed = TASKS[name]
    cut, split, end = bounds(a, year)
    target = MODEL / str(year) / name
    target.mkdir(parents=True, exist_ok=True)
    lock = target / "provenance.json"
    if lock.exists():
        meta = read(lock)
        assert meta["risk_revision"] == a.risk_revision
        assert (
            meta["task"] == list(TASKS[name])
            and meta["day"] == forecast_day(a, year, split)
            and meta["cut"] == a.days[cut - 1]
        )
        assert (
            digest(target / "tree.txt") == meta["model"]
            and digest(target / "scores.npy") == meta["scores"]
        )
        print("reuse", name, year, flush=True)
        return
    first = time.perf_counter()
    i, j, y, maturity = train_target(a, valid, cut, name)
    assert max(i) < maturity < cut <= split
    # Each year contributes roughly equally by trading date, modest emphasis on recent observations.
    counts = np.bincount(i, minlength=cut)
    w = (np.sqrt(np.median(counts[counts > 0]) / counts[i]) * (0.7 + 0.6 * i / cut)).astype(np.float32)
    m = lgb.Dataset(x[i - 60, j], label=y, weight=w, feature_name=COLUMNS, free_raw_data=True)
    obj = "binary" if kind in ("win", "tail") else "regression"
    options = dict(
        objective=obj,
        verbosity=-1,
        learning_rate=0.045,
        num_leaves=21,
        max_depth=6,
        min_data_in_leaf=900,
        lambda_l2=50.0,
        max_bin=63,
        feature_fraction=0.70,
        bagging_fraction=0.8,
        bagging_freq=3,
        num_threads=nt,
        force_col_wise=True,
        seed=seed,
        deterministic=True,
    )
    print("train", name, year, len(i), str(a.days[maturity]), flush=True)
    tree = lgb.train(options, m, num_boost_round=145)
    tree.save_model(str(target / "tree.txt"))
    del m, i, j, y, w
    result = np.full((end - split, len(a.codes)), np.nan, np.float32)
    for start in range(split, end, 30):
        stop = min(end, start + 30)
        ii, jj = np.nonzero(valid[start:stop])
        z = x[ii + start - 60, jj]
        pred = tree.predict(z, num_threads=nt)
        if kind == "tail":
            pred = -pred
        result[ii + start - split, jj] = pred
    assert np.array_equal(np.isfinite(result), valid[split:end])
    np.save(target / "scores.npy", result)
    put(
        lock,
        dict(
            task=list(TASKS[name]),
            day=forecast_day(a, year, split),
            end=str(a.days[end - 1]) if end > split else None,
            cut=str(a.days[cut - 1]),
            latest_label=str(a.days[maturity]),
            embargo=EMBARGO,
            model=digest(target / "tree.txt"),
            scores=digest(target / "scores.npy"),
            risk_revision=a.risk_revision,
            options=options,
            columns=COLUMNS,
            source=source_hash(),
            seconds=round(time.perf_counter() - first, 2),
        ),
    )
    print("done", name, year, round(time.perf_counter() - first, 1), flush=True)
    gc.collect()


def run(start, stop, names, threads):
    a = tape(END if stop >= 2024 else DEV)
    x = get(a)
    valid = eligible(a)
    for name in names:
        for year in range(start, stop + 1):
            train(a, year, name, x, valid, threads)


def predictions(a, name, start=2020):
    pred = np.full((a.n, len(a.codes)), np.nan, np.float32)
    for yr in range(start, int(a.days[-1][:4]) + 1):
        d = MODEL / str(yr) / name
        meta = read(d / "provenance.json")
        assert meta["risk_revision"] == a.risk_revision
        _, s, e = bounds(a, yr)
        assert str(a.days[s]) == meta["day"] > meta["cut"] >= meta["latest_label"]
        assert digest(d / "scores.npy") == meta["scores"]
        pred[s:e] = np.load(d / "scores.npy", mmap_mode="r")
    return pred


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--start", type=int, default=2020)
    cli.add_argument("--stop", type=int, default=2023)
    cli.add_argument("--models", nargs="+", choices=list(TASKS), default=list(TASKS))
    cli.add_argument("--threads", type=int, default=10)
    args = cli.parse_args()
    run(args.start, args.stop, args.models, args.threads)
