"""逐日总市值输入。市值单位为万元，保留供应商原精度，收盘排名前才换算。"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from online.a21337 import provider as src

COUNT = 61


def validate(frame, day):
    src.check(
        frame.index.is_unique
        and frame.index.name == "ts_code"
        and 4500 <= len(frame) < 6000
        and frame.trade_date.eq(day).all(),
        day + " 主板市值源日期、覆盖或唯一性异常",
    )
    cap = pd.to_numeric(frame.total_mv, errors="raise").astype(np.float64)
    src.check(
        np.isfinite(cap).mean() > 0.99 and not (cap <= 0).any(),
        day + " 总市值缺失或无效",
    )
    return cap


def load_day(pro, day, cache):
    """一个交易日只封存一份。回放时 pro 为空，任何输入缺失都终止。"""
    src.date(day)
    file = cache / "valuation" / (day + ".parquet")
    manifest = file.with_suffix(".json")
    if manifest.exists():
        meta = json.loads(manifest.read_bytes())
        src.check(
            meta["day"] == day
            and file.is_file()
            and src.digest(file) == meta["sha256"],
            day + " 总市值缓存校验失败",
        )
        frame = pd.read_parquet(file)
    else:
        src.check(pro is not None, day + " 缺少已封存总市值，离线回放禁止临时补取")
        values = src.query(
            pro, "daily_basic", "ts_code,trade_date,total_mv", trade_date=day
        )
        frame = values.set_index("ts_code").sort_index()
        validate(frame, day)
        src.atomic(file, frame.to_parquet(index=True, compression="zstd"))
        meta = dict(day=day, sha256=src.digest(file))
        src.store(manifest, meta)
    return validate(frame, day), meta["sha256"]


def load(pro, cal, cache, expected=None):
    days = cal["sessions"][-COUNT:]
    src.check(
        len(days) == COUNT and days == sorted(set(days)) and days[-1] == cal["day"],
        "总市值需要含信号日的 61 个交易日",
    )
    if expected is not None:
        src.check(set(expected) == set(days), "总市值快照覆盖日期不符")
    caps, hashes = {}, {}
    for d in days:
        caps[d], hashes[d] = load_day(pro, d, cache)
        if expected is not None:
            src.check(expected[d] == hashes[d], d + " 当日归档使用的总市值已变更")
    return caps, hashes
