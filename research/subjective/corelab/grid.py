"""开发期广搜与二阶段细化。每行账户从现金1开始，所有候选只使用该收盘的信号。"""

from __future__ import annotations

from itertools import product
from time import perf_counter

import numpy as np
import pandas as pd
from numba import config, set_num_threads

from . import account, features, sectors
from .common import (
    BASE_SIZES,
    BASIC_SLOTS,
    BOOK,
    COOL,
    DAY,
    EXIT,
    LIMIT,
    OUT,
    PERIODS,
    RULE,
    SLOTS,
    digest,
    load_panel,
    period,
    read,
    save,
    schema,
)


def coarse(ev):
    return np.asarray(
        list(
            product(
                *(range(v) for v in BASE_SIZES[1:]),
                [0],
                [0],
                [0],
                BASIC_SLOTS,
                range(8),
            )
        ),
        np.int32,
    )


def refine(books, ev):
    keys = books.loc[books.event == ev, list(BOOK)[1:]].values.tolist()
    return np.asarray(
        [
            (*k, *x)
            for k in keys
            for x in product(
                range(len(DAY)),
                range(len(LIMIT)),
                range(len(COOL)),
                SLOTS,
                range(len(EXIT)),
            )
        ],
        np.int32,
    ).reshape(-1, 10)


def init(until, threads=8):
    set_num_threads(min(threads, config.NUMBA_NUM_THREADS))
    p = load_panel(until)
    features.prepare(p)
    bars = account.bars(p)
    return p, bars


def cache(p, src, rebuild=False):
    stamp = str(p.days[-1])
    path = OUT / f"pool_{src}_{stamp}.npz"
    banner = path.with_suffix(".json")
    if rebuild or not banner.exists():
        rows, claims, index, meta = sectors.build_pool(p, src)
        np.savez(path, rows=rows, claims=claims, index=index)
        meta.update(source=src, through=stamp, sha256=digest(path), schema=schema())
        save(banner, meta)
        return rows, claims, index, meta
    meta = read(banner)
    current = schema()
    if (
        meta["through"] != stamp
        or meta["sha256"] != digest(path)
        or any(meta["schema"][k] != current[k] for k in ("price_hash", "protocol"))
    ):
        raise ValueError(f"缓存不匹配 {banner}")
    with np.load(path) as z:
        return z["rows"], z["claims"], z["index"], meta


def frame(ev, params, values):
    df = pd.DataFrame(params, columns=account.PARAM)
    df.insert(0, "event", ev)
    df = df.astype("int8")
    for k, v in zip(account.FIELDS, values.T, strict=True):
        if k in (
            "closed",
            "wins",
            "entry_days",
            "positive_years",
            "open",
            "open_wins",
            "writeoffs",
            "blocked_buys",
            "blocked_sells",
        ):
            df[k] = v.astype(np.int32)
        else:
            df[k] = v
    df["win"] = 100 * df.wins / df.closed.replace(0, np.nan)
    df["all_win"] = (
        100 * (df.wins + df.open_wins) / (df.closed + df.open).replace(0, np.nan)
    )
    if (
        not np.isfinite(df[["total", "dd", "exposure", "cagr"]]).all().all()
        or (df.exposure > 100.000001).any()
    ):
        raise ValueError("账户结果不符合约束")
    return df


def execute(p, bars, src, windows, design, stage, rebuild=False):
    rows, _, index, _ = cache(p, src, rebuild)
    gaps = account.segments(index)
    for ev in range(BASE_SIZES[0]):
        prm = design(ev)
        if not len(prm):
            continue
        t = perf_counter()
        built = features.books(p, rows, index, ev)
        print(
            src,
            ev,
            "选股",
            len(built[0]),
            len(prm),
            round(perf_counter() - t, 2),
            flush=True,
        )
        for w in windows:
            timing = period(p.days, *PERIODS[w])
            val = account.run(prm, p, timing, (bars, gaps), index, built)
            name = OUT / f"{stage}_{src}_{w}_{ev}.parquet"
            frame(ev, prm, val).to_parquet(name, index=False, compression="zstd")
            print(name.name, round(perf_counter() - t, 2), flush=True)
            del val
        del built


def collect(stage, source, window, cols=None):
    paths = sorted(OUT.glob(f"{stage}_{source}_{window}_?.parquet"))
    if not paths or (stage == "grid" and len(paths) != BASE_SIZES[0]):
        raise ValueError("缺少分组文件")
    return pd.concat(
        [pd.read_parquet(path, columns=cols) for path in paths], ignore_index=True
    )


def compact(p, rows, index, rule):
    """单个组合的候选表，用于明细回放。复用原始顺序，避免展开其他组合。"""
    rec = rows[rows[:, 3] == rule["event"]]
    entry, role, age = features.masks(p, rec, index)
    use = (
        ((entry >> rule["entry"]) & 1)
        & ((role >> rule["role"]) & 1)
        & ((age >> rule["age"]) & 1)
    )
    rec = rec[use.astype(bool)]
    d, j, g = rec[:, 0], rec[:, 1], rec[:, 2]
    order = np.lexsort((g, rec[:, 4], j, p.scores[rule["rank"], d, j], d))
    rec = rec[order]
    ptr = np.r_[0, np.cumsum(np.bincount(d, minlength=len(p.days)))].astype(np.int32)[
        None, :
    ]
    ranks = np.arange(len(rec), dtype=np.int32)[None, :]
    return rec, ptr, ranks


def single_params(rule):
    return [0, 0, 0, 0] + [
        rule[k] for k in ("market", "day", "limit", "cool", "slots", "exit")
    ]


def keys(df):
    return df[list(RULE)].to_numpy(dtype=np.int32)
