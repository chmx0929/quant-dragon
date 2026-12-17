"""Audit the union of issuer-specific notices and public CNINFO search results.

Only missing events are added to existing vetoes. The original disclosure
archive remains immutable. A regulation title is a lead, never proof of an
issuer's current legal status.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re
import unicodedata

import pandas as pd

from online.a21337 import provider as src
from research.p01.business_grid.discovery import event_checks, pool, regulatory, strict
from . import old_notices, notice_index as cn
from .data import OUT, put, read, digest

ROOT = OUT / "supplement"
PRIOR = "20141231"
CURRENT = "20261216"
DIRECT = re.compile(r"证监|证券监督|监管局|稽查总队|证券监管|信息披露")
OUTSIDE = re.compile(
    r"反倾销|反补贴|商务部|关税同盟|环境保护|环保局|环境行政|海关|市场监督管理|应急管理|价格监督|安全生产|消防|卫生行政|商务调查|再审案件|商标|专利|反不正当竞争|税务|生态环境|国家外汇"
)
OPINION = re.compile(
    r"是否属于重点支持推进|是否涉及立案调查|是否存在.*立案|是否被.*立案|核查意见|法律意见书|独立财务顾问|会计师事务所.*(?:说明|意见)|律师事务所.*(?:说明|意见)"
)
FINISHED = re.compile(
    r"立案稽查结案|立案调查结案|立案调查终结|立案调查事项结案|立案调查结束|立案调查终止|立案调查结果|立案调查处理结果"
)
DENIAL = re.compile(
    r"不存在.*立案|未受到.*立案|未被.*立案|不涉及.*立案|不予立案|未予立案|未立案|未被.*调查通知"
)
FOLLOW = re.compile(r"进展|补充公告|再次提示|事先告知|风险提示")
ISSUER = re.compile(
    r"本公司|公司及|公司被|公司收到|公司涉嫌|控股股东|实控人|实际控制人|大股东|第一大股东"
)


def excluded(title):
    if (
        OUTSIDE.search(title) or re.search(regulatory.EXCLUDE, title)
    ) and not re.search("证监|证券监督|证券监管|信息披露", title):
        return "非证券监管事项"
    if OPINION.search(title):
        return "中介核查文件"
    if DENIAL.search(title):
        return "标题明确否定"
    if FINISHED.search(title) and not re.search(
        "尚未|未结|未收|未获|另案|新增|新立案", title
    ):
        return "原案处理结果标题"
    return ""


def canon(title):
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", title))


def event(code, day, title, time, origin, url=""):
    return dict(
        code=code,
        day=day,
        title=title.strip(),
        close=pool.visible(day, time),
        morning=strict.morning(day, time),
        origin=origin,
        url=url,
    )


def inventory():
    clause = read(OUT / "notice_contract.json")
    assert clause["sha"] == digest(Path(__file__).with_name("DISCLOSURE_AUDIT.md"))
    oldmeta = read(old_notices.HOME / "totals.json")
    file = old_notices.HOME / "titles.csv"
    assert digest(file) == oldmeta["titles"]
    old = pd.read_csv(file, dtype=str, keep_default_na=False)
    old = old[old.kind.eq("case")].drop_duplicates()
    candidates = cn.load("case")
    assert set(candidates.venue) <= {"SZZB", "SZZX", "SHZB"}
    cn_cases = candidates[candidates.kind.eq("case")].copy()
    source = event_checks.DIR / "cases_verified"
    original = source / "instruments.csv"
    assert digest(original) == read(source / "cases.json")["files"]["instruments"]
    known = pd.read_csv(original, dtype=str, keep_default_na=False)
    ids = {(r.code, Path(r.url).stem) for r in known.itertuples() if r.url}
    registered = {(r.code, r.disclosed, canon(r.title)) for r in known.itertuples()}
    rejected = []
    records = {}
    mapping = defaultdict(list)
    for r in old.itertuples():
        reason = excluded(r.title)
        if reason:
            rejected.append([r.code, r.day, r.title, "issuer", reason, ""])
            continue
        x = event(r.code, r.day, r.title, r.time, "issuer")
        key = (x["code"], x["day"], x["title"])
        if key not in records:
            records[key] = x
            mapping[r.code, canon(r.title)].append(key)
        else:
            for k in ["close", "morning"]:
                records[key][k] = min(records[key][k], x[k])
    same = 0
    for r in cn_cases.itertuples():
        url = cn.URL + r.file if r.file.startswith("finalpage/") else ""
        if (r.code, r.aid) in ids or (r.code, r.date, canon(r.title)) in registered:
            rejected.append(
                [r.code, r.date, r.title, "cninfo", "在原始逐案核验库", url]
            )
            continue
        reason = excluded(r.title)
        if reason:
            rejected.append([r.code, r.date, r.title, "cninfo", reason, url])
            continue
        matches = mapping[r.code, canon(r.title)]
        # Some pre-2015 issuer-date fields differ by one day. Keep the same
        # original key for any existing manual evidence, without moving the
        # information earlier than the dated public announcement.
        close = [
            k for k in matches if abs((src.date(r.date) - src.date(k[1])).days) <= 3
        ]
        if close:
            key = min(
                close, key=lambda x: (abs((src.date(x[1]) - src.date(r.date)).days), x)
            )
            records[key].update(url=url, origin="both")
            same += 1
            continue
        x = event(r.code, r.date, r.title, "", "cninfo", url)
        key = x["code"], x["day"], x["title"]
        records.setdefault(key, x)
    ROOT.mkdir(exist_ok=True, parents=True)
    df = pd.DataFrame([records[k] for k in sorted(records)])
    df["phase"] = df.title.map(lambda s: "followup" if FOLLOW.search(s) else "opening")
    df["party"] = df.title.map(regulatory.parties)
    df.to_csv(ROOT / "additional.csv", index=False)
    audit = pd.DataFrame(
        rejected, columns=["code", "day", "title", "origin", "reason", "url"]
    )
    audit.to_csv(ROOT / "excluded.csv", index=False)
    info = dict(
        issuer=oldmeta,
        queries=len(candidates),
        identified=len(cn_cases),
        duplicates=same,
        distinct=len(df),
        symbols=df.code.nunique(),
        by_source=df.origin.value_counts().to_dict(),
        excluded=audit.reason.value_counts().to_dict(),
        reviewed=digest(original),
        search=digest(cn.HOME / "case.csv"),
        records=digest(ROOT / "additional.csv"),
        exceptions=digest(ROOT / "excluded.csv"),
        policy=clause["sha"],
    )
    put(ROOT / "summary.json", info)
    print(info, flush=True)
    return df


if __name__ == "__main__":
    inventory()
