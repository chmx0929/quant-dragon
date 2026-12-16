"""从全量题名中独立筛查遗漏，完整保留原序列，按披露可得时间补充。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from time import perf_counter
import sys

import numpy as np
import pandas as pd

from . import (
    event_docs as docs,
    issue_docs as issued,
    issuer_titles as titles,
    vesting,
    nested,
)
from .common import init, digest, dump, table
from ..settings import require, OUT

DIR = issued.DIR / "supplement"
COLUMNS = ["ts_code", "ann_date", "title", "url"]
MORE = r"发行情况报告书|发行股份.*实施情况|发行结果公告|实施情况暨|发行.*上市.*报告|上市流通时间变更|履行限售|股份限售承诺|股份锁定承诺|重整计划执行完毕|上市公司股改.*?实施"
OUTSIDE = r"复牌|审核通过|审核结果|发审会|收到.*批复|获得.*批复|受理通知|预案|取消发行|招股说明|询价公告|更新招股|董事会|监事会|回购|额度|股东大会|分配预案|优先股|H股|上市公司独立|股票发行公告"
PROBE = r"结案|行政处罚|调查通知|立案|证监会调查|监管部门调查|被查|调查结束|调查终结|调查终止|不予处罚|事先告知|行政监管决定|撤销调查|行政执法当事人承诺"
WORD = r"增发|发行|股份|配套|限售|股本|解锁|激励|上市|重组|重整|锁定|承诺|股改|解禁|登记|解除|交易完成|被查|调查|处罚|立案|结案|行政执法|事先告知|行政监管决定"


def extra_patterns(frame, known, existing, conditions):
    s = frame.title.fillna("")
    # 上海公司有些仅发发行情况报告书，题名未必有“上市”。
    use = s.str.contains(issued.INC + "|" + MORE) & ~s.str.contains(
        issued.EX + "|" + OUTSIDE
    )
    url = frame.url.str.replace("http://", "https://", regex=False)

    def known_urls(source):
        return url.isin({str(x).replace("http://", "https://") for x in source})

    covered = known_urls(known)
    use &= ~s.str.contains(
        "招股|财务报表|审计报告|路演|申购|摇号|中签|投资风险|募集说明书|询价|发行公告|辅导|符合|申请|问询|工作函|会计师|公开承诺履行情况|招股意向|网下|网上|暂缓|中止|发行安排|发行提示|发行前|首次公开发行.*发行结果|子公司|参股|被投资|划转|债务重组|债务融资"
    )
    legal = s.str.contains(PROBE) & (
        ~s.str.contains(docs.OTHER) | s.str.contains("证监|证券监督")
    )
    proposed = (
        s.str.contains(docs.GRANT)
        & s.str.contains(docs.EXTRA)
        & ~s.str.contains(docs.NO_GRANT)
    )
    code = known_urls(existing)
    legal &= ~s.str.contains(
        "查封|事先告知.*终止上市|终止上市.*事先告知|证券交易所.*事先告知"
    ) | s.str.contains("证监|立案|处罚")
    trigger = (
        s.str.contains("解除限售|限售股|解锁|解限")
        & s.str.contains(vesting.DECIDED)
        & ~s.str.contains(vesting.NOT)
        & ~known_urls(conditions)
    )
    risk = legal & ~code
    grant = proposed & ~code & ~s.str.contains("回购|注销")
    rows = frame.loc[(use & ~covered) | risk | grant | trigger].copy()
    where = rows.index
    rows["purpose"] = np.select(
        [risk.loc[where], grant.loc[where], trigger.loc[where]],
        ["case", "grant", "condition"],
        default="issued",
    )
    rows["key"] = rows.url.map(
        lambda v: sha256(str(v).replace("http://", "https://").encode()).hexdigest()[
            :20
        ]
    )
    return rows


def inventory():
    tic = perf_counter()
    src = pd.read_csv(nested.read(titles.DIR, "sources.csv"))
    known = set(pd.read_csv(issued.DIR / "titles.csv", dtype=str).url)
    existing = set(pd.read_csv(docs.DIR / "verified_documents.csv", dtype=str).url)
    conditions = set(pd.read_csv(docs.DIR / "conditions.csv", dtype=str).url)
    require(len(src) == 3371 and src.absent.sum() == 0, "新公告库不完整")
    saved = []
    broad = []
    for row in src.itertuples():
        f = titles.DIR / "raw" / (row.code + ".parquet")
        require(digest(f) == row.sha, "全量题名已变")
        q = pd.read_parquet(f)
        require(
            q.ann_date.between(titles.START, titles.END).all()
            and q.ts_code.eq(row.code).all()
            and len(q) == row.kept,
            "时点不符",
        )
        s = q.title.fillna("")
        saved.append(q[s.str.contains(WORD)].copy())
        keep = s.str.contains(
            "解禁|解除限售|股改|限售.*(?:流通|上市)|上市流通|调查|结案|立案"
        )
        broad.append(q[keep].copy())
    corpus = pd.concat(saved, ignore_index=True).drop_duplicates(COLUMNS)
    variant = extra_patterns(corpus, known, existing, conditions)
    require(
        not variant.duplicated(COLUMNS).any()
        and variant.groupby("key").url.nunique().eq(1).all(),
        "新记录地址重复",
    )
    data = variant.sort_values(
        ["purpose", "ann_date", "ts_code"], ascending=[True, False, True]
    )
    check = pd.concat(broad, ignore_index=True).drop_duplicates(COLUMNS)
    target = DIR / "source"
    table(target / "titles.csv", data)
    table(target / "evidence.parquet", check)
    counts = data.groupby("purpose").size().to_dict()
    dump(
        target / "audit.json",
        dict(
            total=int(src.kept.sum()),
            new=len(data),
            by=counts,
            universe=len(check),
            files={k: digest(target / k) for k in ("titles.csv", "evidence.parquet")},
        ),
    )
    print(
        len(corpus),
        len(check),
        len(data),
        counts,
        round(perf_counter() - tic, 1),
        flush=True,
    )


def fetch():
    sys.path.append(str(OUT / "reader_more"))
    source = pd.read_csv(
        nested.read(DIR / "source", "titles.csv"), dtype=str, keep_default_na=False
    )
    top = source.drop_duplicates("key", keep="first")
    timer = perf_counter()
    rows = []
    with ThreadPoolExecutor(3) as pool:
        for i, (x, status) in enumerate(
            zip(
                top.itertuples(), pool.map(docs.retrieve, top.itertuples()), strict=True
            ),
            1,
        ):
            status["path"] = x.url.rsplit("/", 1)[-1].upper()
            item = docs.decode(status)
            rows.append(item)
            if i % 50 == 0 or i == len(top):
                table(DIR / "progress.csv", pd.DataFrame(rows))
                print(
                    i,
                    len(top),
                    x.purpose,
                    sum("error" in a for a in rows),
                    round(perf_counter() - timer, 2),
                    flush=True,
                )
    z = source.merge(pd.DataFrame(rows), on="key", validate="many_to_one")
    require(len(z) == len(source), "公告有缺漏")
    table(DIR / "documents.csv", z)
    dump(
        DIR / "audit.json",
        dict(
            source=digest(DIR / "source/audit.json"),
            items=len(z),
            unique=len(top),
            files={f: digest(DIR / f) for f in ("progress.csv", "documents.csv")},
        ),
    )


def main():
    init()
    ch = argparse.ArgumentParser()
    ch.add_argument("mode", choices=["inventory", "retrieve"])
    args = ch.parse_args()
    if args.mode == "inventory":
        inventory()
    else:
        info = json.loads((DIR / "source/audit.json").read_bytes())
        require(info["total"] == 4102134, "需复核来源数量")
        fetch()


if __name__ == "__main__":
    main()
