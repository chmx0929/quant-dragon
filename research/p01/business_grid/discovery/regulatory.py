"""额外的证监会案件关联复核。仅用于加严，不解除已被原流程标记的风险。"""

import argparse
from datetime import datetime
import re
from pathlib import Path
import unicodedata
import numpy as np
import pandas as pd
from online.p01 import roles_risk
from ..settings import require
from . import optical, vesting
from .common import init, dump, table, digest

DIR = vesting.DIR
SUPERVISION = r"证监(?:会|局|立案)|证券监督管理委员会|证券监管局"
OPENING = r"立案|调查通知书|收到.{0,10}调查通知"
CLOSED = r"行政处罚决定书|不予(?:行政)?处罚(?:决定)?|结案通知|结案告知|结案公告|调查结束|调查终结|终止调查|撤销立案|不再调查|撤案通知"
FUTURE = (
    r"尚未|未被|未收到|未结案|未立案|不予立案|未取得|不存在|是否存在|未对|并无|不涉及"
)
EXCLUDE = r"诉讼|公安|刑事|仲裁|法院|破产|保险|民事|知识产权|劳动争议|审理程序|纪律审查|检察|环境保护|生态环境|消防|海关|税务|市场监督|价格监督|安全生产|工业和信息化"
DOCUMENT = r"法律意见|核查意见|说明.*是否|专项意见|律师事务所|独立财务顾问|董事会意见|评级|关注公告|风险评估|书面意见|赔偿诉讼"
NUMBER = re.compile(
    r"(?:证监立案字?|调查通字|调查字|立案编号|稽查通字|立案告知书编号)[\[\(【〔:\-号]*((?:\d[\]\)】〕\[\-]?){6,14})"
)
PARTY = r"控股股东|实际控制人|实控人|第一大股东|持股.{0,8}(?:以上|%)股东|大股东|股东"
IGNORE = r"独立董事|监事|董秘|董事会秘书|总经理|原董事|高管|高级管理|子公司|员工|财务负责人|会计师|中介机构"


def parties(title):
    phrase = title.split("关于", 1)[-1]
    owner = re.search(PARTY, phrase) is not None
    issuer = re.search(
        r"^(本公司|公司(?:及|被|收|遭|涉)|上市公司|本企业)|公司与(?:控股|实际)", phrase
    )
    if owner:
        return "共同" if issuer else "股东"
    if not issuer and (re.search(IGNORE, phrase) or not roles_risk._relevant(phrase)):
        return "其他"
    return "公司"


def normalize(raw):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", raw))


def decode(title, pages):
    title = normalize(title)
    first = normalize("".join(pages)[:3200])
    previous = set()
    for note in re.finditer(
        r"(20\d\d年\d{1,2}月\d{1,2}日).{0,18}(?:披露|刊登|发布).{0,60}(?:立案告知书|调查通知书|调查通知|立案调查)",
        first,
    ):
        try:
            previous.add(datetime.strptime(note[1], "%Y年%m月%d日").strftime("%Y%m%d"))
        except ValueError:
            continue
    controls = bool(re.search(SUPERVISION, title))
    important = controls or bool(re.search(SUPERVISION, first))
    tag = parties(title)
    keys = sorted(
        set(filter(None, (re.sub(r"\D+", "", s) for s in NUMBER.findall(first))))
    )
    start = re.search(OPENING, title)
    finish = re.search(CLOSED, title)
    both = re.search("处罚事先告知", title) and "行政处罚决定书" in title
    excluded = bool(re.search(DOCUMENT, title)) or (
        not controls and bool(re.search(EXCLUDE, title))
    )
    action = "其他"
    if not excluded and tag != "其他" and not re.search(FUTURE, title):
        if finish and important and ("事先告知" not in title or both):
            action = "结束"
        elif start and (
            important or (not first and re.search("立案告知书|立案调查通知", title))
        ):
            action = "开始"
    return dict(
        party=tag,
        evidence="标题" if controls else "正文" if important else "待确认",
        action=action,
        numbers="|".join(keys),
        references="|".join(sorted(previous)),
        progress=bool(re.search("进展|补充公告|再次提示", title)),
    )


def classify(prefix):
    source = vesting.read_documents(prefix)
    rows = []
    for x in source[source.purpose.eq("case")].itertuples():
        pages, method = optical.text(x)
        tags = decode(x.title, pages)
        rows.append(
            dict(**vesting.common(x), **tags, key=x.key, sha=x.sha, method=method)
        )
    extra = Path(__file__).with_name("supplemental_disclosures.csv")
    earlier = {x["url"] for x in rows}
    for x in pd.read_csv(extra, dtype=str, keep_default_na=False).itertuples():
        if x.url in earlier:
            continue
        rows.append(
            dict(
                **vesting.common(x),
                **decode(x.title, []),
                key=x.number,
                sha=digest(extra),
                method=x.source,
            )
        )
    return pd.DataFrame(rows)


def intervals(q, clock, stop):
    def result(x, y=None, reason="未见相符决定"):
        return dict(
            code=x.code,
            party=x.party,
            start=getattr(x, clock),
            end="" if y is None else getattr(y, clock),
            filing=x.disclosed,
            closing="" if y is None else y.disclosed,
            open_key=x.key,
            close_key="" if y is None else y.key,
            method=reason,
            opening=x.title,
            closure="" if y is None else y.title,
            open_url=x.url,
            close_url="" if y is None else y.url,
        )

    kept = []
    z = q[(q[clock] <= stop) & (q.action != "其他")].copy()
    z["priority"] = z.action.map({"开始": 1, "结束": 0})
    for code, items in z.sort_values([clock, "disclosed", "priority", "title"]).groupby(
        "code"
    ):
        current = []
        for x in items.itertuples():
            ids = set(filter(None, x.numbers.split("|")))
            exact = [r for r in current if ids.intersection(r.numbers.split("|"))]
            same = [
                r
                for r in current
                if r.party == x.party or r.party == "共同" or x.party == "共同"
            ]
            if x.action == "开始":
                if exact or (same and (x.progress or not ids)):
                    continue
                current.append(x)
            elif x.action == "结束":
                hit = exact
                reason = "同立案编号"
                if not hit and not ids:
                    referenced = [
                        r for r in same if r.disclosed in x.references.split("|")
                    ]
                    if len(referenced) == 1:
                        hit = referenced
                        reason = "原文引用立案公告日"
                if not hit and len(same) == 1 and not (ids and same[0].numbers):
                    hit = same
                    reason = "同类主体单一在办"
                for r in hit:
                    kept.append(result(r, x, reason))
                    current.remove(r)
        kept.extend(result(r) for r in current)
    return pd.DataFrame(kept)


def compile_periods(prefix, stop="20261204"):
    folder = DIR / ("cases_" + prefix)
    z = classify(prefix)
    table(folder / "instruments.csv", z)
    result = []
    for key in ("close_seen", "open_seen"):
        periods = intervals(z, key, stop)
        table(folder / (key + ".csv"), periods)
        result.append(periods)
    log = dict(
        stop=stop,
        catalog=len(z),
        methods=z.method.value_counts().to_dict(),
        actions=z.action.value_counts().to_dict(),
        opened=len(result[0]),
        resolution=result[0].method.value_counts().to_dict(),
        files={
            k: digest(folder / (k + ".csv"))
            for k in ["instruments", "close_seen", "open_seen"]
        },
    )
    dump(folder / "cases.json", log)
    print(log, flush=True)
    return result


def masks(a, prefix):
    p = a.p
    days = np.array(p.days)
    result = []
    for states in compile_periods(prefix, p.days[a.stop - 1]):
        active = np.zeros_like(p.available)
        for r in states.itertuples():
            if r.code not in p.col:
                continue
            t = days.searchsorted(r.start)
            last = days.searchsorted(r.end) if r.end else a.stop
            require(t <= last, "证监会案件时序异常")
            active[t:last, p.col[r.code]] = True
        result.append(active)
    return tuple(result)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--prefix", choices=["partial", "verified"], default="verified")
    opt = cli.parse_args()
    init()
    compile_periods(opt.prefix)


if __name__ == "__main__":
    main()
