"""补齐自然日公告、逐持有人解禁与每日风险警示。无凭证、无持有人名落盘。"""

import argparse
import json
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd
import numpy as np
from research.p01.verify_online import PRICE
from ..disclosures import client
from ..settings import START, END, require
from .common import ROOT, init, digest, table, dump

DIR = ROOT / "inputs"
SPECS = {
    "notice": ("anns_d", "ts_code,ann_date,title,url,rec_time", "ann_date", 2000),
    "float": (
        "share_float",
        "ts_code,ann_date,float_date,float_share,float_ratio,holder_name,share_type",
        "float_date",
        10000,
    ),
    "special": (
        "stock_st",
        "ts_code,name,trade_date,type,type_name",
        "trade_date",
        900,
    ),
}
# 保留对照生产所需关键词，补充监管调查的其他常见用语。
KEYS = "立案|调查|结案|行政处罚|处罚决定|事先告知|监管措施|警示函|公开谴责|通报批评|监管函|撤销|终止|被查|不予处罚|告知书|责令改正|不再追究|不再进行"
LOCAL = threading.local()
LOCK = threading.Lock()
NEXT = {}


def windows(name):
    if name == "notice":
        for d in pd.date_range("20180101", END):
            yield d.strftime("%Y%m%d"), d.strftime("%Y%m%d")
    elif name == "float":
        # 新股网下配售名单单月可超过 offset 的上限。按历史全部主板代码取，不遗漏已退市企业。
        with np.load(PRICE, allow_pickle=False) as z:
            codes = z["codes"].tolist()
        for c in codes:
            yield c, (pd.Timestamp(END) + pd.Timedelta(days=30)).strftime("%Y%m%d")
    else:
        start = pd.Timestamp(START)
        last = pd.Timestamp(END)
        while start <= last:
            end = min(start + pd.Timedelta(days=13), last)
            yield start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
            start = end + pd.Timedelta(days=1)


def query(method, **opts):
    for attempt in range(6):
        try:
            if not hasattr(LOCAL, "api"):
                LOCAL.api = client()
            with LOCK:
                when = max(time.monotonic(), NEXT.get(method, 0.0))
                NEXT[method] = when + 0.31
            time.sleep(max(0.0, when - time.monotonic()))
            return getattr(LOCAL.api, method)(**opts)
        except Exception as exc:
            if attempt >= 5:
                raise RuntimeError(method + " " + type(exc).__name__) from None
            time.sleep(1.6 ** (attempt + 1))


def clean(name, frame):
    if name == "notice":
        keep = frame.title.fillna("").str.contains(KEYS)
        return frame.loc[keep].copy()
    if name == "float":
        # 同一公司可在预案、提示性公告等不同公告日披露同一解禁事实。此处不合并不同公告日。
        frame = frame[frame.ann_date.fillna("99999999") <= END].copy()
        frame["holder_key"] = pd.util.hash_pandas_object(
            frame.holder_name.fillna(""), index=False
        ).astype("uint64")
        frame = frame.drop(columns="holder_name")
    return frame


def get_one(task):
    name, first, last = task
    method, fields, axis, limit = SPECS[name]
    folder = "special_paged" if name == "special" else name
    path = DIR / folder / (first + ".parquet")
    meta = path.with_suffix(".json")
    if path.is_file() and meta.is_file():
        old = json.loads(meta.read_bytes())
        require(
            old["last"] == last and old["sha256"] == digest(path),
            "补数缓存口径变化 " + first,
        )
        return old
    args = (
        dict(ann_date=first)
        if name == "notice"
        else dict(start_date=first, end_date=last)
    )
    if name == "float":
        args.update(start_date=START, ts_code=first)
    chunks = []
    total = 0
    previous = None
    for page in range(512):
        df = query(method, limit=limit, offset=total, fields=fields, **args)
        require(
            df is not None
            and len(df) <= limit
            and set(df.columns) == set(fields.split(",")),
            "字段缺失 " + name + first,
        )
        start = START if name == "float" else first
        if name == "float":
            require((df.ts_code == first).all(), "解禁股票越界")
        require(df[axis].between(start, last).all(), f"{first} 供应商返回越界")
        if len(df):
            fp = pd.util.hash_pandas_object(df, index=False).to_numpy().tobytes()
            require(previous != fp, "供应商未分页 " + first)
            previous = fp
        total += len(df)
        chunks.append(clean(name, df))
        if len(df) < limit:
            break
    else:
        raise RuntimeError("超出分页范围 " + first)
    valid = [df for df in chunks if len(df)]
    z = (pd.concat(valid, ignore_index=True) if valid else chunks[0]).drop_duplicates()
    if name == "special":
        require(len(z) > 0, "ST 清单整段空白 " + first)
    table(path, z)
    info = dict(
        source=method,
        first=first,
        last=last,
        pages=len(chunks),
        raw=total,
        kept=len(z),
        sha256=digest(path),
    )
    dump(meta, info)
    return info


def combine(name):
    rows = []
    parts = []
    for first, last in windows(name):
        folder = "special_paged" if name == "special" else name
        f = DIR / folder / (first + ".parquet")
        meta = json.loads(f.with_suffix(".json").read_bytes())
        require(meta["sha256"] == digest(f) and last == meta["last"], "文件不一致")
        rows.append(meta)
        if meta["kept"]:
            parts.append(pd.read_parquet(f, use_threads=False))
    info = pd.DataFrame(rows)
    a = pd.concat(parts, ignore_index=True).drop_duplicates()
    require(not a.empty, "整体数据空")
    if name == "special":
        days = pd.read_csv(ROOT.parent / "market_days.csv", dtype={"day": str})
        require(
            set(a.trade_date) == set(days.day)
            and a.groupby("trade_date").size().min() > 50,
            "ST 日期或行数不足",
        )
    table(DIR / (name + "_requests.csv"), info)
    table(DIR / (name + ".parquet"), a)
    print(
        name,
        len(rows),
        "raw",
        info.raw.sum(),
        "kept",
        len(a),
        "multipage",
        sum(info.pages > 1),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("sources", nargs="+", choices=list(SPECS))
    parser.add_argument("--workers", default=2, type=int)
    opt = parser.parse_args()
    init()
    for name in opt.sources:
        tasks = [(name, start, end) for start, end in windows(name)]
        start = time.monotonic()
        with ThreadPoolExecutor(max_workers=opt.workers) as pool:
            jobs = {pool.submit(get_one, task): task for task in tasks}
            errors = []
            for i, f in enumerate(as_completed(jobs), 1):
                try:
                    f.result()
                except Exception as err:
                    errors.append((jobs[f][1], str(err)[:120]))
                    if len(errors) <= 6:
                        print("problem", errors[-1], flush=True)
                if i % 50 == 0 or i == len(tasks):
                    print(
                        name,
                        i,
                        len(tasks),
                        len(errors),
                        round(time.monotonic() - start, 1),
                        flush=True,
                    )
        require(not errors, str(len(errors)) + " 分块未完成")
        combine(name)


if __name__ == "__main__":
    main()
