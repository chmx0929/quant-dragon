"""按证券取全量公告题名，独立于自然日关键字抓取，核对立案及早期解禁线索。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from time import perf_counter
import pandas as pd
from ..peers import load_panel
from ..settings import require
from . import strict, inputs, vintage
from .common import init, table, digest, dump

DIR = strict.ROOT / "event_review"
FIRST = "20150101"
LAST = "20261215"
HIT = r"立案|调查|结案|处罚|告知书|违法|被查|证监|证券监督|终止侦查|限售|解锁|授予|激励|认购|发行结果|登记完成|上市报告书|股份上市|股票上市|股份变动|员工持股|锁定期|限转股"


def span(code, start, end):
    vintage.throttle()
    q = inputs.query(
        "anns_d",
        ts_code=code,
        start_date=start,
        end_date=end,
        fields=vintage.SERIES["anns_d"][0],
        limit=5500,
    )
    if not len(q):
        return pd.DataFrame(columns=vintage.SERIES["anns_d"][0].split(","))
    require(
        q.ts_code.eq(code).all() and q.ann_date.between(start, end).all(),
        code + "范围越界",
    )
    if len(q) < 1950:
        return q
    d = pd.date_range(start, end)
    require(len(d) > 1, "单日单公司公告超限")
    mid = len(d) // 2
    a = span(code, start, d[mid - 1].strftime("%Y%m%d"))
    b = span(code, d[mid].strftime("%Y%m%d"), end)
    z = pd.concat([a, b], ignore_index=True)
    require(len(z) >= len(q), "公告分段计数不一致 " + code)
    return z


def one(code):
    path = DIR / "announcements" / (code + ".parquet")
    meta = path.with_suffix(".json")
    if meta.exists():
        obj = json.loads(meta.read_bytes())
        require(
            digest(path) == obj["sha"]
            and obj["first"] == FIRST
            and obj["last"] == LAST,
            "证券公告缓存变化",
        )
        return obj
    q = span(code, FIRST, LAST)
    keep = q.loc[q.title.fillna("").str.contains(HIT)].drop_duplicates(
        ["ann_date", "title", "url"]
    )
    table(path, keep)
    obj = dict(
        code=code, first=FIRST, last=LAST, n=len(q), k=len(keep), sha=digest(path)
    )
    dump(meta, obj)
    return obj


def guard(code):
    try:
        return one(code)
    except Exception as exc:
        return dict(code=code, error=type(exc).__name__)


def traded():
    orders = []
    for label in ("focus", "duo", "handoff", "pilots", "forward/20261215"):
        q = pd.read_parquet(strict.ROOT / label / "orders.parquet")
        q = q[q.entry.ne("") & q.entry.notna()]
        orders.append(q[["code", "entry", "signal", "algo"]].assign(source=label))
    return (
        pd.concat(orders, ignore_index=True)
        .drop_duplicates()
        .sort_values(["signal", "code", "algo"])
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--trades", action="store_true")
    opt = cli.parse_args()
    init()
    p, _ = load_panel()
    subset = traded()
    focus = ["002212.SZ", "603083.SH", "000672.SZ", *subset.code]
    codes = list(dict.fromkeys(focus if opt.trades else [*focus, *p.codes]))
    table(DIR / "represented.csv", subset)
    begin = perf_counter()
    print("all", len(codes), "traded", subset.code.nunique(), flush=True)
    records = []
    with ThreadPoolExecutor(4) as ex:
        for i, obj in enumerate(ex.map(guard, codes), 1):
            records.append(obj)
            if i % 100 == 0 or "error" in obj or i == 3:
                print(
                    i,
                    len(codes),
                    obj["code"],
                    obj.get("error", ""),
                    round(perf_counter() - begin, 1),
                    flush=True,
                )
    frame = pd.DataFrame(records)
    suffix = "transactions" if opt.trades else "full"
    table(DIR / (suffix + ".csv"), frame)
    require("error" not in frame, "存在未完成的公告采集，请核验")
    print(len(frame), int(frame.n.sum()), int(frame.k.sum()), flush=True)


if __name__ == "__main__":
    main()
