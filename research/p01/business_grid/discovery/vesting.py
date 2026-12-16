"""从实际公告原件估计限售期的起点，使用已披露的信息，绝不倒推解禁时间。"""

import re
import argparse
from collections import Counter
from datetime import datetime
import json
import pandas as pd
from . import event_docs as docs, optical, pool, strict
from .common import table, init, dump, digest
from ..settings import require

DIR = docs.DIR
DATE = r"(20\d\d年\d{1,2}月\d{1,2}日)"
REG = re.compile(
    r"(?:注册登记完成|上市|登记完成|完成登记|登记)(?:之)?(?:日期|日|时间)(?:为|是|定于)?[:为]?(?:于)?"
    + DATE
)
GRANTED = re.compile(r"授予(?:日|日期|时间)(?:为|是|定于)?[:为]?(?:于)?" + DATE)
MONTHS = re.compile(
    r"(?P<prefix>.{0,27}?)(?<!\d)(?P<m>\d{1,2})个月\)?(?:[之以]?后|届满|期满)"
)
DECIDED = r"达成|成就|满足|可解除限售|解锁条件已"
NOT = r"未达|未成|尚未|未能|不满足|未满足|不符合|终止|失效|业绩未|律师|顾问|法律|核查意见|独立董事|监事会意见"


def read_documents(prefix):
    file = DIR / (prefix + "_documents.csv")
    require(
        digest(file)
        == json.loads((DIR / (prefix + "_manifest.json")).read_bytes())["sha"],
        "公告清单变化",
    )
    return pd.read_csv(file, dtype=str, keep_default_na=False)


def stamp(day):
    return datetime.strptime(day, "%Y%m%d")


def find_date(regex, txt, ann, back):
    possibilities = []
    for m in regex.finditer(txt):
        try:
            date = datetime.strptime(m[1], "%Y年%m月%d日")
        except ValueError:
            continue
        if -31 <= (stamp(ann) - date).days <= back:
            possibilities.append((date.strftime("%Y%m%d"), m.start()))
    if not possibilities:
        return None, -1
    day = Counter(x[0] for x in possibilities).most_common(1)[0][0]
    return day, next(i for d, i in possibilities if d == day)


def date_plus(code, month):
    return (pd.Timestamp(code) + pd.DateOffset(months=month)).strftime("%Y%m%d")


def page(pages, x):
    if x < 0:
        return 0
    for i, txt in enumerate(pages, 1):
        if x < len(txt):
            return i
        x -= len(txt)
    raise ValueError("页码超过原件")


def phases(ann, pages):
    txt = "".join(pages)
    reg, p1 = find_date(REG, txt, ann, 100)
    grant, p2 = find_date(GRANTED, txt, ann, 220)
    periods = {}
    for m in MONTHS.finditer(txt):
        k = int(m["m"])
        if k < 6 or k > 72:
            continue
        prefix = re.sub(r"\d年\($", "", m["prefix"])
        if not re.search("登记|完成|授予|上市|日起|之日|交易|解除限售|解锁期", prefix):
            continue
        is_grant = (
            re.search(r"授予(?:日|之日|的当日)(?:起|后|之日起)?$", prefix) is not None
        )
        if re.search("股票期权|行权期", prefix) and not re.search(
            "限制性|限售|解锁", prefix
        ):
            continue
        if is_grant:
            base, loc, detail = grant, p2, "授予"
        else:
            base, loc, detail = reg, p1, "登记上市"
        if base is None:
            base, loc, detail = reg or grant or ann, p1 if reg else p2, "替代起点"
        key = (base, k)
        if key not in periods:
            periods[key] = dict(
                anchor=base,
                months=k,
                role=detail,
                registration=reg or "",
                registration_page=page(pages, p1),
                source_page=page(pages, loc),
                period_page=page(pages, m.start("m")),
                estimated=detail == "替代起点",
            )
    if not periods:
        base = reg or ann
        for k in (12, 24, 36):
            periods[base, k] = dict(
                anchor=base,
                months=k,
                role="缺少明确限售期",
                registration=reg or "",
                registration_page=page(pages, p1),
                source_page=page(pages, p1),
                period_page=0,
                estimated=True,
            )
    return list(periods.values())


def common(x):
    return dict(
        code=x.ts_code,
        disclosed=x.ann_date,
        title=x.title,
        url=str(x.url).replace("http://", "https://"),
        close_seen=pool.visible(x.ann_date, x.rec_time),
        open_seen=strict.morning(x.ann_date, x.rec_time),
    )


def build(source, all_titles):
    rows = []
    for x in source[source.purpose.eq("grant")].itertuples():
        pages, method = optical.text(x)
        meta = common(x)
        for part in phases(x.ann_date, pages):
            rows.append(
                dict(
                    **meta,
                    **part,
                    key=x.key,
                    sha=x.sha,
                    first=date_plus(part["anchor"], part["months"]),
                    alternate=date_plus(
                        part["registration"] or part["anchor"], part["months"]
                    ),
                    kind="期限",
                    method=method,
                )
            )
    title = all_titles.title
    unblocked = (
        title.str.contains("解锁|解除限售|解限|限售股")
        & title.str.contains(DECIDED)
        & ~title.str.contains(NOT)
    )
    for x in all_titles[unblocked].itertuples():
        rows.append(
            dict(
                **common(x),
                anchor=x.ann_date,
                months=0,
                role="公告",
                source_page=0,
                period_page=0,
                estimated=False,
                first=x.ann_date,
                alternate=x.ann_date,
                kind="条件",
            )
        )
    q = pd.DataFrame(rows)
    require(
        (q.disclosed <= q.close_seen).all() and (q.disclosed <= q.open_seen).all(),
        "过早获知",
    )
    return q.sort_values(["code", "disclosed", "first", "title"])


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--partial", action="store_true")
    a = cli.parse_args()
    init()
    prefix = "partial" if a.partial else "verified"
    doc = read_documents(prefix)
    catalog = docs.inventory(a.partial)
    if a.partial:
        catalog = catalog[catalog.ts_code.isin(doc.ts_code)]
    q = build(doc, catalog)
    rows = q[q.kind.eq("期限")]
    path = DIR / (prefix + "_vesting.csv")
    table(path, q)
    summary = dict(
        terms=len(rows),
        notices=rows.key.nunique(),
        evidence=rows[~rows.estimated].key.nunique(),
        subjects=q.code.nunique(),
        announcements=len(q) - len(rows),
        hash=digest(path),
    )
    dump(path.with_suffix(".json"), summary)
    print(summary, flush=True)
    print(
        rows[
            (rows.code.eq("002212.SZ") & rows.disclosed.eq("20201102"))
            | (rows.code.eq("603083.SH") & rows.disclosed.eq("20230203"))
        ][
            ["code", "disclosed", "role", "anchor", "months", "first", "estimated"]
        ].to_string(index=False)
    )


if __name__ == "__main__":
    main()
