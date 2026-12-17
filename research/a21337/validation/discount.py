"""Additional development families for intraday pullbacks. Hyperparameters are fixed across years."""

from __future__ import annotations

import argparse
import gc
import time
import numpy as np

from engine.a21337_factors import COLUMNS, MARKET
from .data import DEV, END, OUT, tape, digest, put, read
from . import execution as ex, learn, factors

# Limit (bp), horizon, target, number of leaves, seed, include market state, newest training sessions.
EXPERIMENTS = {
    "m000": (0, 1, "net", 21, 17, False, 0),
    "m160": (-160, 1, "net", 21, 53, False, 0),
    "m050": (-50, 1, "net", 21, 208, False, 0),
    "m100": (-100, 1, "net", 21, 231, False, 0),
    "m200": (-200, 1, "net", 21, 269, False, 0),
    "m300": (-300, 1, "net", 21, 331, False, 0),
    "m400": (-400, 1, "net", 21, 387, False, 0),
    "m160b": (-160, 1, "net", 32, 479, False, 0),
    "m160s": (-160, 1, "net", 10, 491, False, 0),
    "m2": (-160, 2, "net", 21, 503, False, 0),
    "m3": (-160, 3, "net", 21, 602, False, 0),
    "w100": (-100, 1, "win", 21, 631, False, 0),
    "w200": (-200, 1, "win", 21, 685, False, 0),
    "mneg": (-160, 1, "down", 21, 690, False, 0),
    "mshort": (-160, 1, "net", 21, 910, False, 645),
    "mday": (-160, 1, "intraday", 21, 107, False, 0),
    "mnet": (-160, 1, "absolute", 21, 157, True, 0),
    "mtape": (-160, 1, "net", 21, 173, True, 0),
    "mdeny": (-160, 1, "uncond", 21, 199, True, 0),
    "ma100": (-100, 1, "uncond", 21, 1001, False, 0),
    "ma200": (-200, 1, "uncond", 21, 1019, False, 0),
    "ma300": (-300, 1, "uncond", 21, 1099, False, 0),
    "mclose": (-160, 1, "close", 21, 1172, False, 0),
    "mnight": (-160, 1, "overnight", 21, 1191, False, 0),
}
ROOT = OUT / "discount"


def labels(a, valid, cut, task):
    cap, hold, obj, _, _, _, last = EXPERIMENTS[task]
    q = ex.quotes(a)
    short = ex.Quotes(*[f[:cut] for f in q[:-1]], min(q.exact, cut))
    r, stamp = ex.forward(short, valid[:cut], cap, hold, ex.DAY)
    observed = (stamp > 0) & (stamp < cut)
    observed[: max(learn.START, cut - last if last else 0)] = False
    filled = observed & np.isfinite(r)
    mask = filled.copy()
    if obj == "intraday":
        # Focus on orders filled after the opening print. The opening is a label, never a feature.
        trigger = np.roll(a.open[:cut].astype(np.int64), -1, axis=0)
        ref = np.roll(a.ref[:cut].astype(np.int64), -1, axis=0)
        mask &= trigger * 10000 >= ref * (10000 + cap)
    if obj == "win":
        values = (r > 1.0e-6).astype(np.float32)
    elif obj == "down":
        values = (r < -2.5).astype(np.float32)
    else:
        if obj in ("close", "overnight"):
            i, j = np.nonzero(filled)
            mark = a.mark[i + 1, j]
            sale = a.opening[stamp[i, j], j].copy()
            delayed = ~a.sale[stamp[i, j], j]
            if delayed.any():
                d, c = stamp[i[delayed], j[delayed]], j[delayed]
                sale[delayed] = a.floor[d, c] * 0.01 * a.factor[d, c]
            assert np.isfinite(mark).all() and np.isfinite(sale).all()
            over = sale / np.maximum(mark, 1.0e-10)
            if obj == "overnight":
                r[i, j] = 100 * (over - 1)
            else:
                reliable = over > 0
                mask[i[~reliable], j[~reliable]] = False
                r[i, j] = 100 * ((1 + r[i, j] / 100) / np.maximum(over, 1.0e-8) - 1)
        fixed = np.where(mask, np.clip(r, -15.0, 15.0), 0.0)
        mean = fixed.sum(axis=1) / np.maximum(1, mask.sum(axis=1))
        values = fixed - (0.15 if obj == "absolute" else 0.85) * mean[:, None]
        if obj == "uncond":
            values = np.where(filled, values, 0.0)
            mask = observed
    i, j = np.nonzero(mask)
    assert np.isfinite(values[i, j]).all() and max(i) < cut
    return i, j, values[i, j].astype(np.float32), int(stamp[i, j].max())


def features(x, m, i, j, context):
    v = x[i - 60, j]
    if context:
        v = np.column_stack((v, m[i].astype(np.float32)))
    return v


def train(a, valid, x, m, name, year, threads, *, destination=ROOT, additional=()):
    import lightgbm as lgb

    cap, hold, target, leaves, seed, context, last = EXPERIMENTS[name]
    cut, s, e = learn.bounds(a, year)
    home = destination / str(year) / name
    home.mkdir(exist_ok=True, parents=True)
    lock = home / "provenance.json"
    if lock.exists() and read(lock).get("risk_revision") == a.risk_revision:
        z = read(lock)
        assert z["spec"] == list(EXPERIMENTS[name]) and z["cut"] == a.days[cut - 1]
        assert digest(home / "scores.npy") == z["scores"] and digest(home / "tree.txt") == z["model"]
        print("reuse", name, year, flush=True)
        return
    tic = time.perf_counter()
    i, j, y, end = labels(a, valid, cut, name)
    assert end < cut and max(i) < end
    counts = np.bincount(i, minlength=cut)
    w = np.sqrt(np.median(counts[counts > 0]) / counts[i]) * (0.7 + 0.6 * i / cut)
    columns = COLUMNS + list(additional) + (["mkt_" + k for k in MARKET] if context else [])
    binary = target in ("win", "down")
    options = dict(
        objective="binary" if binary else "regression",
        num_leaves=leaves,
        max_depth=6,
        learning_rate=0.045,
        num_threads=threads,
        force_col_wise=True,
        deterministic=True,
        min_data_in_leaf=900,
        max_bin=63,
        lambda_l2=50.0,
        seed=seed,
        feature_fraction=0.70,
        bagging_fraction=0.8,
        bagging_freq=3,
        verbosity=-1,
    )
    d = lgb.Dataset(
        features(x, m, i, j, context), label=y, weight=w.astype(np.float32), feature_name=columns
    )
    print("train", name, year, len(i), a.days[end], flush=True)
    rounds = 145 if leaves != 10 else 210
    tree = lgb.train(options, d, num_boost_round=rounds)
    tree.save_model(str(home / "tree.txt"))
    del i, j, d, y, w
    result = np.full((e - s, len(a.codes)), np.nan, np.float32)
    for k in range(s, e, 24):
        day_idx, r = np.nonzero(valid[k : min(k + 24, e)])
        pred = tree.predict(features(x, m, day_idx + k, r, context), num_threads=threads)
        result[day_idx + k - s, r] = -pred if target == "down" else pred
    assert np.array_equal(np.isfinite(result), valid[s:e])
    np.save(home / "scores.npy", result)
    put(
        lock,
        dict(
            params=options,
            rounds=rounds,
            spec=EXPERIMENTS[name],
            risk_revision=a.risk_revision,
            day=learn.forecast_day(a, year, s),
            last=str(a.days[e - 1]) if e > s else None,
            cut=str(a.days[cut - 1]),
            latest_label=str(a.days[end]),
            columns=columns,
            model=digest(home / "tree.txt"),
            scores=digest(home / "scores.npy"),
            source=digest(__file__),
            seconds=round(time.perf_counter() - tic, 2),
        ),
    )
    print("done", name, year, round(time.perf_counter() - tic, 1), flush=True)


def run(start, stop, tasks, threads):
    a = tape(END if stop >= 2024 else DEV)
    valid = learn.eligible(a)
    x = factors.get(a)
    m = factors.daily(a)
    for task in tasks:
        for year in range(start, stop + 1):
            train(a, valid, x, m, task, year, threads)
            gc.collect()


def predictions(a, key, start=2020, destination=ROOT):
    p = np.full((a.n, len(a.codes)), np.nan, np.float32)
    for yr in range(start, int(a.days[-1][:4]) + 1):
        home = destination / str(yr) / key
        z = read(home / "provenance.json")
        cut, s, e = learn.bounds(a, yr)
        assert a.days[s] == z["day"] > z["cut"] == a.days[cut - 1] >= z["latest_label"]
        assert digest(home / "scores.npy") == z["scores"]
        p[s:e] = np.load(home / "scores.npy", mmap_mode="r")
    return p


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--start", type=int, default=2020)
    cli.add_argument("--stop", type=int, default=2023)
    cli.add_argument("--threads", type=int, default=10)
    cli.add_argument("--tasks", nargs="+", choices=list(EXPERIMENTS), default=list(EXPERIMENTS))
    args = cli.parse_args()
    run(args.start, args.stop, args.tasks, args.threads)
