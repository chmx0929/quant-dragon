"""历史成分旁证。独立抓取每日指数目录和题材成分，绝不以现有成分表覆盖过去。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter, sleep
import json
import re
import unicodedata
import pandas as pd
from ..settings import require, END
from .common import ROOT, init, table, dump, digest
from . import inputs, vintage, strict

DIR = strict.ROOT / "external_groups"
THRESHOLDS = {
    "dc_index": "20241220",
    "tdx_index": "20250328",
    "kpl_concept_cons": "20241014",
}
FIELDS = {
    "dc_index": "trade_date,ts_code,name,idx_type,leading_code,up_num,down_num,pct_change",
    "tdx_index": "trade_date,ts_code,name,idx_type,idx_count",
    "kpl_concept_cons": "trade_date,ts_code,name,con_code,hot_num",
}
BATCH = {"dc_index": 4800, "tdx_index": 1000, "kpl_concept_cons": 2800}


def standard(s):
    # 只处理后缀和全半角。跨供应商近义词映射另立有依据的表。
    value = unicodedata.normalize("NFKC", str(s)).casefold()
    value = re.sub(r"\s+", "", value)
    return re.sub(r"(?:概念板块|概念股|概念)$", "", value)


def themes():
    z = pd.read_csv(ROOT / "features/dates.csv", dtype={"listed": str, "first": str})
    require(len(z) == 323 and z.k.is_unique, "概念原池变化")
    z["simple"] = z.name.map(standard)
    require(z.simple.is_unique, "需人工消解同名")
    return z


def request(source, day):
    fields = FIELDS[source]
    size = BATCH[source]
    start = 0
    last = None
    items = []
    for _ in range(48):
        vintage.throttle()
        q = inputs.query(
            source, trade_date=day, fields=fields, offset=start, limit=size
        )
        if not len(q):
            require(last is None, "后续页为空 " + source + day)
            return pd.DataFrame(columns=fields.split(","))
        require(
            q.trade_date.eq(day).all()
            and len(q) <= size
            and set(q) == set(fields.split(",")),
            "成分目录日期或字段变化 " + source + day,
        )
        if last is not None:
            check = q.head(20)
            require(
                check.astype(str).values.tolist() == last.astype(str).values.tolist(),
                "相邻分页错位 " + source + day,
            )
        items.append(q if last is None else q.iloc[20:])
        if len(q) < size:
            break
        last = q.tail(20)
        start += size - 20
    else:
        raise ValueError("分页未截止 " + source + day)
    z = pd.concat(items, ignore_index=True)
    subset = (
        ["ts_code", "con_code"]
        if source == "kpl_concept_cons"
        else ["ts_code", "idx_type"]
    )
    require(
        not z.duplicated(subset).any() and z.ts_code.notna().all(),
        "成分目录主键重复 " + source + day,
    )
    return z


def one(job):
    source, day = job
    file = DIR / source / (day + ".parquet")
    info = file.with_suffix(".json")
    if info.is_file():
        record = json.loads(info.read_bytes())
        require(
            digest(file) == record["hash"] and record["fields"] == FIELDS[source],
            "缓存指纹变化",
        )
        return record
    for attempt in range(3):
        try:
            q = request(source, day)
            break
        except ValueError:
            if attempt == 2:
                raise
            sleep(1.0 + attempt)
    table(file, q)
    record = dict(
        source=source,
        day=day,
        n=len(q),
        codes=q.ts_code.nunique(),
        hash=digest(file),
        fields=FIELDS[source],
    )
    dump(info, record)
    return record


def safe(job):
    try:
        return one(job)
    except Exception as ex:
        return dict(source=job[0], day=job[1], error=type(ex).__name__)


def catalog(source):
    inventory = pd.read_csv(DIR / (source + ".csv"), dtype={"day": str})
    require("error" not in inventory, "行情提取未完成")
    parts = []
    for row in inventory.itertuples():
        file = DIR / source / (row.day + ".parquet")
        require(row.hash == digest(file), "目录或成分指纹变动")
        if row.n:
            parts.append(pd.read_parquet(file))
    return pd.concat(parts, ignore_index=True)


def link(source):
    z = catalog(source)
    if "idx_type" in z:
        # 例如 2025-10-29 东财同一代码在概念与行业两套目录中并存，成分接口无法消歧。
        duplicate = z.duplicated(["trade_date", "ts_code"], keep=False)
        table(DIR / (source + "_ambiguous.csv"), z[duplicate])
        z = z[z.idx_type.eq("概念板块") & ~duplicate].copy()
    else:
        z = z[["ts_code", "trade_date", "name"]].drop_duplicates().copy()
    z["simple"] = z.name.map(standard)
    z = z.merge(
        themes()[["simple", "k", "first", "listed", "name"]].rename(
            columns={"name": "theme"}
        ),
        on="simple",
        how="left",
        validate="many_to_one",
    )
    z.loc[
        z.k.notna() & ((z["first"] > z.trade_date) | (z.listed > z.trade_date)), "k"
    ] = float("nan")
    z = z.rename(columns={"name": "source_name"})
    columns = ["ts_code", "source_name", "simple", "k", "theme"]
    report = (
        z.groupby(columns, dropna=False)
        .trade_date.agg(["min", "max", "size"])
        .reset_index()
    )
    table(DIR / (source + "_names.csv"), report)
    path = DIR / (source + "_links.parquet")
    table(path, z)
    print(
        source,
        z.k.nunique(),
        z.ts_code.nunique(),
        z.trade_date.nunique(),
        len(z),
        flush=True,
    )


def dates():
    d = pd.read_csv(ROOT / "features/market.csv", dtype={"day": str}).day.tolist()
    require(len(d) == 1192 and d[-1] == END, "交易日历变化")
    return d


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--sources", nargs="+", choices=THRESHOLDS, default=list(THRESHOLDS)
    )
    cli.add_argument("--limit", type=int, default=0)
    opts = cli.parse_args()
    init()
    themes()
    start = perf_counter()
    for name in opts.sources:
        jobs = [(name, d) for d in dates() if d >= THRESHOLDS[name]]
        if opts.limit:
            jobs = jobs[: opts.limit]
        data = []
        with ThreadPoolExecutor(4) as pool:
            for i, item in enumerate(pool.map(safe, jobs), 1):
                data.append(item)
                if i % 100 == 0 or i == len(jobs) or "error" in item:
                    print(
                        name,
                        i,
                        len(jobs),
                        item.get("error", ""),
                        item["day"],
                        round(perf_counter() - start, 1),
                        flush=True,
                    )
        if not opts.limit:
            frame = pd.DataFrame(data)
            table(DIR / (name + ".csv"), frame)
            if "error" not in frame:
                link(name)
    print("catalogs complete", flush=True)


if __name__ == "__main__":
    main()
