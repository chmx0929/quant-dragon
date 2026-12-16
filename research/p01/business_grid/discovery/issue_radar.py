"""早期发行信息与监管进展。历日风险条目中没有实际解禁日字段。"""

from dataclasses import dataclass
import argparse
import json
import re
import sys
import numpy as np
import pandas as pd
from . import (
    issue_docs as ids,
    issue_extra as ix,
    nested,
    optical,
    pool,
    regulatory as law,
    vesting,
)
from .common import init, dump, digest, table
from ..settings import OUT, END, require

DIR = ids.DIR / "combined"
ANNOUNCED = ("明示", "延期截止")
EXPLICIT = ANNOUNCED + ("登记", "上市", "首发上市")
ALL = EXPLICIT + ("受理", "披露日近似")
LEGAL_BASE = law.DIR / "cases_verified"
NEW = r"行政处罚.{0,18}事先告知|事先告知.{0,10}行政处罚|(?:证监|证券监督管理委员会).{0,30}(?:调查进展|调查的?进展|调查情况|调查结果|调查风险|调查[^，。]{0,10}提示)|(?:涉嫌|收到).{0,25}稽查(?:通知|调查)|行政执法当事人承诺"
EXCLUDED = r"非公开发行股票申请|否定意见|法律意见|核查意见|情况说明.{0,10}意见|处罚他人|审计机构|会计师事务所|证券服务机构|保荐机构|律师事务所|征求意见|交易所.{0,10}终止上市|对公司无影响"
CASE_END = r"收到.{0,40}行政处罚决定书|收到.{0,40}结案通知书|终止调查|结案告知|收到.{0,25}不予处罚决定"


@dataclass(frozen=True)
class Risk:
    label: str
    origins: tuple
    post: int
    cases: bool = True
    early: int = 30


RULES = (
    Risk("现有严格池", (), 0, False),
    Risk("增加立案线索", (), 0),
    Risk("明示日期", ANNOUNCED, 0),
    Risk("含登记期限", EXPLICIT, 0),
    Risk("含登记延15日", EXPLICIT, 15),
    Risk("含登记延60日", EXPLICIT, 60),
    Risk("含近似延60日", ALL, 60),
    Risk("含近似延365日", ALL, 365),
    Risk("只用登记与上市", ("登记", "上市", "首发上市"), 60),
    Risk("只用首发", ("首发上市",), 60),
    Risk("明示延60日", ANNOUNCED, 60),
)


def extended(title, pages, row):
    text = law.normalize(title)
    body = law.normalize("".join(pages)[:3500])
    if (
        row["action"] != "其他"
        or row["party"] == "其他"
        or re.search(law.DOCUMENT + "|" + EXCLUDED, text)
    ):
        return row
    if not re.search(law.SUPERVISION, text + body) or not re.search(NEW, text):
        return row
    if re.search(CASE_END, text) or re.search(
        "未收到|未被调查|未被处罚|未予立案|不存在被|尚未收到", text
    ):
        return row
    if re.search(law.EXCLUDE, text) and not re.search(law.SUPERVISION, text):
        return row
    return {**row, "action": "开始", "progress": True}


def instruments(source, extra):
    # 已有公告仍按原判定，用原件复核新增或原来不构成事件的行。
    meta = json.loads((LEGAL_BASE / "cases.json").read_bytes())
    base = LEGAL_BASE / "instruments.csv"
    require(digest(base) == meta["files"]["instruments"], "案件题名变化")
    q = pd.read_csv(base, dtype=str, keep_default_na=False)
    q = q[q.disclosed <= END].copy()
    q["progress"] = q.progress.eq("True")
    prior = q[q.action.ne("其他")].copy()
    data = [prior.assign(qualification="已有")]
    other = set(q[q.action.eq("其他")].key)
    blocks = []
    for frame, tag in (
        (source[source.key.isin(other)], "早期"),
        (extra[extra.purpose.eq("case")], "增补"),
    ):
        for x in frame[frame.purpose.eq("case") & frame.ann_date.le(END)].itertuples():
            pages, method = optical.text(x)
            details = law.decode(x.title, pages)
            changed = extended(x.title, pages, details)
            note = tag + ("进展" if changed != details else "原规则")
            blocks.append(
                dict(
                    **vesting.common(x),
                    **changed,
                    key=x.key,
                    sha=x.sha,
                    method=method,
                    qualification=note,
                )
            )
    data.append(pd.DataFrame(blocks))
    result = pd.concat(data, ignore_index=True)
    require(
        (result.open_seen >= result.disclosed).all()
        and (result.close_seen >= result.disclosed).all(),
        "监管信息提前",
    )
    return result


def unique_issue(report, days):
    # 对于相同承诺，保留每一次当时能看到的时间，不因后续修订删除第一次推算。
    z = days.copy()
    require(
        z.origin.isin(ALL).all()
        and (z.disclosed <= z.close_seen).all()
        and (z.disclosed <= z.open_seen).all(),
        "原件时点有误",
    )
    good = report[report.trusted.eq("True") & report.method.isin(("文字", "识别"))]
    trust = good.set_index(["ts_code", "key", "ann_date"]).index
    present = z.set_index(["code", "key", "disclosed"]).index
    require(present.isin(trust).all(), "期限缺少来源")
    listed = z.origin.eq("首发上市")
    require(
        (z.loc[listed, "start"] <= z.loc[listed, "close_seen"]).all()
        and (z.loc[listed, "start"] <= z.loc[listed, "open_seen"]).all(),
        "借用挂牌前的证券清单",
    )
    return z.drop_duplicates(
        [
            "code",
            "key",
            "due",
            "origin",
            "months",
            "disclosed",
            "open_seen",
            "close_seen",
        ]
    )


def embargo(day, visible):
    return max(pool.plus(day), visible)


def prepare(sources, target):
    files = []
    summary = []
    for root, partial in sources:
        base = root / ("checking" if partial else "checked")
        folder = base if partial else root
        docs = pd.read_csv(
            nested.read(base, "documents.csv"), dtype=str, keep_default_na=False
        )
        q = pd.read_csv(
            nested.read(folder / "terms", "calendar.csv"),
            dtype=str,
            keep_default_na=False,
        )
        used = unique_issue(docs, q[q.disclosed.le(END)])
        files.append(docs)
        summary.append(used)
    periods = pd.concat(summary, ignore_index=True)
    periods["close_seen"] = [
        embargo(d, v)
        for d, v in zip(periods.disclosed, periods.close_seen, strict=True)
    ]
    require((periods.disclosed <= END).all(), "样本后公告不得参与")
    table(target / "calendar.csv", periods)
    verified = law.DIR / "verified_documents.csv"
    original = vesting.read_documents("verified")
    instruments_all = instruments(original, pd.concat(files, ignore_index=True))
    require((instruments_all.disclosed <= END).all(), "立案信息越界")
    # 开盘当日前 09:00 可见风险可以否决。新增公告当晚不重新分配下单资格。
    is_new = (instruments_all.qualification != "已有") & instruments_all.action.eq(
        "开始"
    )
    instruments_all.loc[is_new, "close_seen"] = [
        embargo(d, v)
        for d, v in zip(
            instruments_all.loc[is_new, "disclosed"],
            instruments_all.loc[is_new, "close_seen"],
            strict=True,
        )
    ]
    table(target / "classified.csv", instruments_all)
    result = {}
    for c in ("open_seen", "close_seen"):
        intervals = law.intervals(instruments_all, c, END)
        more = intervals[intervals.open_key.isin(instruments_all[is_new].key)]
        table(target / (c + ".csv"), intervals)
        table(target / (c + "_new.csv"), more)
        result[c] = dict(
            total=len(intervals), added=len(more), unresolved=int(more.end.eq("").sum())
        )
    names = [
        "calendar",
        "classified",
        "open_seen",
        "close_seen",
        "open_seen_new",
        "close_seen_new",
    ]
    dump(
        target / "audit.json",
        dict(
            events=len(periods),
            issuers=periods.code.nunique(),
            new=int(is_new.sum()),
            review=result,
            old=digest(verified),
            source=digest(__file__),
            files={k + ".csv": digest(target / (k + ".csv")) for k in names},
        ),
    )
    print(
        len(periods),
        periods.origin.value_counts().to_dict(),
        result,
        int(is_new.sum()),
        flush=True,
    )


def read(root, kind):
    return pd.read_csv(
        nested.read(root, kind + ".csv"), dtype=str, keep_default_na=False
    )


def case_flags(p, q):
    days = np.asarray(p.days)
    out = np.zeros((len(days), len(p.codes)), bool)
    for x in q.itertuples():
        if x.code not in p.col:
            continue
        start = int(days.searchsorted(x.start))
        end = int(days.searchsorted(x.end)) if x.end else len(days)
        require(end >= start, "案件公告倒序")
        out[start:end, p.col[x.code]] = True
    return out


def windows(p, q, rule):
    days = np.asarray(p.days)
    close = np.zeros((len(days), len(p.codes)), bool)
    opened = close.copy()
    subset = q.loc[
        q.origin.isin(rule.origins) & q.code.isin(p.col),
        ["code", "close_seen", "open_seen", "due"],
    ].drop_duplicates()
    for x in subset.itertuples(index=False):
        left = int(days.searchsorted(pool.plus(x.due, -rule.early)))
        right = int(days.searchsorted(pool.plus(x.due, rule.post), side="right"))
        j = p.col[x.code]
        if left >= right:
            continue
        opened[max(left, int(days.searchsorted(x.open_seen))) : right, j] = True
        close[max(left - 1, 0, int(days.searchsorted(x.close_seen))) : right, j] = True
    return close, opened


def exclusion(p, root, rules=RULES):
    q = read(root, "calendar")
    x = case_flags(p, read(root, "close_seen"))
    y = case_flags(p, read(root, "open_seen"))
    for rule in rules:
        a, b = windows(p, q, rule)
        yield (a | x, b | y) if rule.cases else (a, b)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--trial", choices=("checking", "initial", "complete"), default="complete"
    )
    a = cli.parse_args()
    init()
    sys.path.append(str(OUT / "reader_more"))
    sources = [(ids.DIR, a.trial == "checking")]
    if a.trial == "complete":
        sources.append((ix.DIR, False))
    prepare(sources, DIR / a.trial)


if __name__ == "__main__":
    main()
