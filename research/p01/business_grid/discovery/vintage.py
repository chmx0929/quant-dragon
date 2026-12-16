"""回补早一期完全独立的行情和公告。只缓存历史公开数据，限流且可分段重启。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import time
import json

import pandas as pd
from ..settings import require
from .common import ROOT, init, table, dump, digest
from .inputs import query, KEYS

DIR = ROOT / "history"
SRC = DIR / "source"
START = "20151201"
END = "20211231"
APP = "20150101"
SERIES = {
    "daily": (
        "ts_code,trade_date,open,high,low,close,pre_close,vol,amount,pct_chg",
        5800,
    ),
    "daily_basic": ("ts_code,trade_date,total_mv,circ_mv", 5800),
    "adj_factor": ("ts_code,trade_date,adj_factor", 5800),
    "stk_limit": ("ts_code,trade_date,up_limit,down_limit", 5600),
    "stock_st": ("ts_code,name,trade_date,type,type_name", 850),
    "share_float": ("ts_code,ann_date,float_date,float_ratio", 4500),
    "anns_d": ("ts_code,ann_date,title,url,rec_time", 5500),
    "index_daily": ("ts_code,trade_date,close", 3200),
    "ths_daily": ("ts_code,trade_date,close", 2200),
}
SLOW_LOCK = Lock()
tick = 0.0


def throttle():
    global tick
    with SLOW_LOCK:
        now = time.monotonic()
        begin = max(now, tick)
        tick = begin + 0.37
    time.sleep(max(begin - now, 0))


def notices(key, opts, fetcher=query, limit=None):
    """供应商同代码内次序不稳定。翻页必须回退到末只股票的第一行。"""
    fields, default = SERIES["anns_d"]
    limit = limit or default
    parts = []
    offset = 0
    boundary = None
    for _ in range(128):
        throttle()
        q = fetcher("anns_d", fields=fields, limit=limit, offset=offset, **opts)
        if q.empty and not parts:
            return pd.DataFrame(columns=fields.split(","))
        require(
            0 < len(q) <= limit and set(q) == set(fields.split(",")),
            "公告字段或分页长度变化 " + key,
        )
        require(
            q.ann_date.eq(key).all() and q.ts_code.is_monotonic_decreasing,
            "公告日期或排序异常 " + key,
        )
        require(
            boundary is None or q.ts_code.iloc[0] == boundary, "公司边界错位 " + key
        )
        if len(q) < limit:
            parts.append(q)
            return pd.concat(parts, ignore_index=True)
        boundary = q.ts_code.iloc[-1]
        part = q[q.ts_code != boundary]
        require(len(part) > 0, "单一公司超过分页限制 " + key)
        offset += len(part)
        parts.append(part)
    raise RuntimeError("公告分页未结束 " + key)


def page(method, key, opts):
    if method == "anns_d":
        return notices(key, opts)
    fields, limit = SERIES[method]
    data = []
    count = 0
    previous = None
    for _ in range(160):
        throttle()
        q = query(method, fields=fields, limit=limit, offset=max(0, count - 1), **opts)
        if q.empty:
            require(not data, "分页中止 " + method + key)
            break
        require(set(q) == set(fields.split(",")), "历史接口变化 " + method)
        if data:
            require(
                q.iloc[0].fillna("").to_list() == previous,
                "历史分页不连续 " + method + " " + key,
            )
            q = q.iloc[1:]
        data.append(q)
        count += len(q)
        if len(q) < limit - int(len(data) > 1):
            break
        previous = q.iloc[-1].fillna("").to_list()
    else:
        raise RuntimeError("历史分页未结束 " + method + key)
    if not data:
        return pd.DataFrame(columns=fields.split(","))
    return pd.concat(data, ignore_index=True)


def one(work):
    name, key, opts = work
    path = SRC / name / (key + ".parquet")
    meta = path.with_suffix(".json")
    if meta.exists() and path.exists():
        record = json.loads(meta.read_bytes())
        require(
            record["sha256"] == digest(path) and record["opts"] == opts,
            "缓存指纹变化 " + name + key,
        )
        return record
    z = page(name, key, opts)
    raw = len(z)
    if name == "anns_d":
        require(z.ann_date.eq(key).all(), "公告日不符")
        z = z.loc[z.title.fillna("").str.contains(KEYS)].copy()
    elif name == "share_float":
        require(
            z.float_date.between(opts["start_date"], opts["end_date"]).all(),
            "解禁日期不符",
        )
        z = z[z.ann_date.fillna("99999999") <= END].drop_duplicates(
            ["ts_code", "ann_date", "float_date"]
        )
    elif name in ("ths_daily", "index_daily"):
        require(
            z.ts_code.eq(key).all() and z.trade_date.is_unique, "非本指数或重复行情"
        )
        require(z.trade_date.between(START, END).all(), "指数日期错误")
    elif name == "stock_st":
        require(
            z.trade_date.between(opts["start_date"], opts["end_date"]).all(),
            "ST日期不符",
        )
    else:
        require(
            z.trade_date.eq(key).all() and z.ts_code.is_unique and len(z) > 1500,
            "日线板块缺失 " + name + key,
        )
    table(path, z)
    x = dict(name=name, key=key, opts=opts, raw=raw, keep=len(z), sha256=digest(path))
    dump(meta, x)
    return x


def intervals(start, end, n):
    day = pd.Timestamp(start)
    while day <= pd.Timestamp(end):
        last = min(day + pd.Timedelta(days=n - 1), pd.Timestamp(end))
        yield day.strftime("%Y%m%d"), last.strftime("%Y%m%d")
        day = last + pd.Timedelta(days=1)


def jobs(calendar):
    totals = pd.read_csv(ROOT / "features/dates.csv", dtype=str)
    require(len(totals) == 323 and totals.code.is_unique, "概念池变化")
    for row in totals.itertuples():
        if row.listed <= END:
            yield (
                "ths_daily",
                row.code,
                dict(ts_code=row.code, start_date=max(START, row.listed), end_date=END),
            )
    for a, b in intervals("20170101", "20220130", 10):
        yield "share_float", a, dict(start_date=a, end_date=b)
    for a, b in intervals(START, END, 5):
        yield "stock_st", a, dict(start_date=a, end_date=b)
    for t in calendar:
        for name in ("daily", "adj_factor", "stk_limit", "daily_basic"):
            yield name, t, dict(trade_date=t)
    for a, _ in intervals(APP, "20171231", 1):
        yield "anns_d", a, dict(ann_date=a)


def safe(task):
    try:
        return one(task)
    except Exception as exc:
        text = (
            str(exc)[:130]
            if isinstance(exc, (ValueError, RuntimeError))
            else type(exc).__name__
        )
        return dict(name=task[0], key=task[1], error=text)


def fetch():
    cli = argparse.ArgumentParser()
    cli.add_argument("--only", nargs="+", default=list(SERIES), choices=list(SERIES))
    opt = cli.parse_args()
    init()
    info = one(
        (
            "index_daily",
            "000001.SH",
            dict(ts_code="000001.SH", start_date=START, end_date=END),
        )
    )
    cal = pd.read_parquet(SRC / "index_daily/000001.SH.parquet").sort_values(
        "trade_date"
    )
    require(len(cal) == 1484 and info["raw"] == len(cal), "预备行情日历有缺口")
    table(DIR / "calendar.csv", cal)
    tasks = [s for s in jobs(cal.trade_date) if s[0] in opt.only]
    start = time.monotonic()
    print("tasks", len(tasks), flush=True)
    rec = []
    errors = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        for base in range(0, len(tasks), 96):
            for row in pool.map(safe, tasks[base : base + 96]):
                if "error" in row:
                    errors.append(row)
                    print("issue", row, flush=True)
                else:
                    rec.append(row)
            print(
                base + len(tasks[base : base + 96]),
                len(tasks),
                tasks[base][0],
                len(errors),
                round(time.monotonic() - start, 1),
                flush=True,
            )
            if len(errors) > 15:
                break
    dest = DIR / (
        "raw" if set(opt.only) == set(SERIES) else "part_" + "_".join(opt.only)
    )
    table(dest.with_suffix(".csv"), pd.DataFrame(rec))
    dump(
        dest.with_suffix(".json"), dict(tasks=len(tasks), done=len(rec), errors=errors)
    )
    require(not errors and len(rec) == len(tasks), "需补拉未通过项目")


if __name__ == "__main__":
    fetch()
