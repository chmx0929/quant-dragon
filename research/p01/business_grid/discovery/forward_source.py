"""锁定后逐日补充公开数据。12 月延伸与主样本隔离，始终保留初次抓取的快照。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path
import argparse
import json
from unittest.mock import patch
import pandas as pd
from . import inputs, strict, vintage, pool
from .common import table, dump, digest, init
from ..settings import require

ROOT = strict.ROOT / "forward"
HASH = "17308ec0e2daa23aadcd86392bb289a6a5c686e74ca30acd082af08dc46f4087"
LAST = "20261204"
LIMIT = "20261216"
SH = timezone(timedelta(hours=8))
EXTRA = {
    "suspend_d": ("ts_code,trade_date,suspend_timing,suspend_type", 2200),
    "limit_list_d": ("trade_date,ts_code,limit,limit_times", 2200),
    "trade_cal": ("cal_date,is_open", 2200),
}
QUOTES = (
    "daily",
    "daily_basic",
    "stk_limit",
    "adj_factor",
    "stock_st",
    "suspend_d",
    "ths_daily",
    "limit_list_d",
    "index_daily",
)


def verify():
    path = ROOT / "lock.json"
    require(digest(path) == HASH, "预设文件与登记不一致")
    spec = json.loads(path.read_bytes())
    require(spec["asof"] == LAST, "截止日变动")
    for filename, sha in spec["hashes"].items():
        require(digest(Path(filename)) == sha, "预设依赖变动 " + filename)
    return spec


def load(folder, name, key):
    path = folder / name / (key + ".parquet")
    record = json.loads(path.with_suffix(".json").read_bytes())
    require(record["digest"] == digest(path), "缓存变动 " + str(path))
    return pd.read_parquet(path)


def pull(folder, name, key, opts):
    path = folder / name / (key + ".parquet")
    if path.exists() and path.with_suffix(".json").exists():
        record = json.loads(path.with_suffix(".json").read_bytes())
        require(record["opts"] == opts, "请求变动 " + str(path))
        return load(folder, name, key)
    rows = vintage.page(name, key, opts)
    require(
        len(rows) or name in ("anns_d", "suspend_d", "share_float"),
        "行情为空 " + name + " " + key,
    )
    if name in QUOTES:
        require(rows.trade_date.eq(key).all(), "日期错位 " + name + key)
        if name not in ("suspend_d", "limit_list_d", "stock_st"):
            require(rows.ts_code.is_unique, "证券重复 " + name + key)
        if name == "limit_list_d":
            require(not rows.duplicated(["ts_code", "limit"]).any(), "涨停记录重复")
        if name in ("daily", "adj_factor", "daily_basic", "stk_limit"):
            require(len(rows) >= 4500, "全市行情覆盖不足 " + name + key)
    elif name == "share_float":
        require(
            rows.float_date.between(opts["start_date"], opts["end_date"]).all(),
            "解禁日期越界",
        )
    observed = len(rows)
    if name == "anns_d":
        rows = inputs.clean("notice", rows)
    table(path, rows)
    record = dict(
        opts=opts,
        fetched=datetime.now(SH).isoformat(),
        source=observed,
        stored=len(rows),
        digest=digest(path),
    )
    dump(path.with_suffix(".json"), record)
    return rows


def requests(days, last):
    for day in days:
        for name in QUOTES:
            args = {"trade_date": day}
            if name == "index_daily":
                args["ts_code"] = "000001.SH"
            elif name == "suspend_d":
                args["suspend_type"] = "S"
            yield name, day, args
    for day, _ in vintage.intervals(pool.plus(LAST), last, 1):
        yield "anns_d", day, dict(ann_date=day)
    for d, e in vintage.intervals(pool.plus(LAST), pool.plus(last, 30), 3):
        yield "share_float", d, dict(start_date=d, end_date=e)


def fetch(last):
    init()
    verify()
    now = datetime.now(SH)
    require(
        LAST < last <= LIMIT
        and (
            last < now.strftime("%Y%m%d")
            or (now.strftime("%Y%m%d") == last and now.hour >= 20)
        ),
        "超出预设收盘截点",
    )
    folder = ROOT / last / "source"
    with patch.dict(vintage.SERIES, EXTRA):
        cal = pull(
            folder,
            "trade_cal",
            last,
            dict(exchange="SSE", start_date=LAST, end_date=pool.plus(last, 7)),
        )
        opens = (
            cal.loc[cal.is_open.astype(int).eq(1)]
            .sort_values("cal_date")
            .cal_date.tolist()
        )
        days = [d for d in opens if d <= last]
        require(
            days[0] == LAST and days[-1] == last and opens[-1] > last, "交易日历异常"
        )
        jobs = list(requests(days, last))

        def work(task):
            name, key, opts = task
            try:
                frame = pull(folder, *task)
            except Exception as exc:
                print("error", name, key, str(exc)[:120], flush=True)
                return dict(name=name, key=key, count=-1)
            return dict(name=name, key=key, count=len(frame))

        with ThreadPoolExecutor(3) as run:
            stats = pd.DataFrame(run.map(work, jobs))
    table(folder / "queries.csv", stats)
    print(
        stats.groupby("name").agg(
            minimum=("count", "min"), maximum=("count", "max"), calls=("count", "size")
        ),
        flush=True,
    )
    require(stats["count"].ge(0).all(), "延伸行情未补齐")
    dump(
        folder / "complete.json",
        dict(
            days=days,
            next_day=next(d for d in opens if d > last),
            lock=HASH,
            sha=digest(folder / "queries.csv"),
            last=last,
        ),
    )


def main():
    opt = argparse.ArgumentParser()
    opt.add_argument("--last", default="20261215")
    fetch(opt.parse_args().last)


if __name__ == "__main__":
    main()
