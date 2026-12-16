"""补齐不在近期主板清单的早期证券公告，并核对退市日与证券代码。"""

import argparse
from hashlib import sha256
import re
import sys
from unittest.mock import patch

import pandas as pd

from . import (
    early_notices as en,
    early_settlement as es,
    event_docs as docs,
    issue_docs as iss,
    issue_extra as ix,
    issue_terms as terms,
    issue_validate as verify,
    issuer_titles,
    nested,
    optical,
    prior_input,
    release_dates as rd,
    release_source as rs,
    vesting,
)
from ..settings import OUT, require
from .common import init, digest, table, dump

DIR = iss.DIR / "former"


def source():
    titles = pd.read_parquet(nested.read(en.DIR, "titles.parquet"))
    base = docs.wanted(titles)
    extra = ix.extra_patterns(titles, [], [], [])
    issues = titles[
        titles.title.str.contains(iss.INC) & ~titles.title.str.contains(iss.EX)
    ].assign(purpose="issued")
    formal = rs.check(titles).assign(purpose="release")
    evidence = pd.read_csv(nested.read(es.DIR / "recent", "positions.csv"), dtype=str)
    dates = evidence[evidence.settlement.eq("无法变现")].groupby("code").delist.first()
    rows = []
    for code, day in dates.items():
        f = pd.read_parquet(issuer_titles.DIR / "raw" / (code + ".parquet"))
        final = f[
            f.title.str.contains("股票终止上市|终止上市暨摘牌|股票摘牌", na=False)
            & ~f.title.str.contains(
                "可能|风险|事先|提示|拟|将被|进展|财务顾问|可转换|债券"
            )
            & f.ann_date.le(day)
        ]
        require(len(final) > 0, "未检出正式摘牌公告 " + code)
        rows.append(
            final.sort_values("ann_date").tail(1).assign(purpose="delist", expected=day)
        )
    q = pd.concat([base, extra, issues, formal, *rows], ignore_index=True)
    q["key"] = q.url.map(
        lambda v: sha256(str(v).replace("http://", "https://").encode()).hexdigest()[
            :20
        ]
    )
    q = q.drop_duplicates(["ts_code", "ann_date", "key", "purpose"]).sort_values(
        ["purpose", "ts_code", "ann_date"]
    )
    require(
        q.groupby("key").url.nunique().eq(1).all() and len(rows) == 12, "公告筛选不完整"
    )
    dest = DIR / "source"
    table(dest / "titles.csv", q)
    dump(
        dest / "audit.json",
        dict(
            records=len(q),
            unique=q.key.nunique(),
            counts=q.purpose.value_counts().to_dict(),
            files={"titles.csv": digest(dest / "titles.csv")},
        ),
    )
    print(len(q), q.key.nunique(), q.purpose.value_counts().to_dict(), flush=True)


def delisting(z):
    receipts = []
    for row in z.itertuples():
        pages, method = optical.text(row)
        matched = []
        ticker = row.ts_code.split(".")[0]
        for i, p in enumerate(pages):
            for m in terms.STAMP.finditer(p):
                d = terms.valid_date(m)
                if d == row.expected:
                    context = p[max(m.start() - 20, 0) : m.end() + 20]
                    if re.search("摘牌|终止上市", context):
                        matched.append((i + 1, context))
        require(
            matched and any(ticker in p for p in pages),
            "摘牌日期需要复核 " + row.ts_code,
        )
        receipts.append(
            dict(
                code=row.ts_code,
                day=row.expected,
                ann=row.ann_date,
                method=method,
                page=matched[0][0],
                text=matched[0][1],
                sha=row.sha,
                url=row.url.replace("http://", "https://"),
            )
        )
    return pd.DataFrame(receipts)


def validate():
    sys.path.append(str(OUT / "reader_more"))
    z = verify.read(DIR, False)
    if "error" not in z:
        z["error"] = ""
    report = verify.verify(z)
    checkpoint = DIR / "checked"
    table(checkpoint / "documents.csv", report)
    table(checkpoint / "missing.csv", report[report.method.eq("无正文")])
    print(report.method.value_counts(), flush=True)
    table(checkpoint / "delisting.csv", delisting(report[report.purpose.eq("delist")]))
    grants = vesting.build(
        report, pd.read_parquet(nested.read(en.DIR, "titles.parquet"))
    )
    table(checkpoint / "grants.csv", grants)
    mature, annotations = rd.extract(report[report.purpose.eq("release")])
    table(checkpoint / "formal.csv", mature)
    table(checkpoint / "annotations.csv", annotations)
    dump(
        checkpoint / "audit.json",
        dict(
            reports=len(report),
            files={
                k: digest(checkpoint / k)
                for k in [
                    "documents.csv",
                    "missing.csv",
                    "delisting.csv",
                    "grants.csv",
                    "formal.csv",
                    "annotations.csv",
                ]
            },
        ),
    )
    master = prior_input.rd.read(prior_input.v7_universe.CACHE)["stocks"]
    terms.calculate(report[report.purpose.eq("issued")], master, DIR / "terms")


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=["titles", "fetch", "read", "verify"])
    a = cli.parse_args()
    init()
    if a.task == "titles":
        source()
    if a.task == "fetch":
        with patch.object(ix, "DIR", DIR):
            ix.fetch()
    if a.task == "read":
        with patch.object(sys, "argv", [sys.argv[0], "--prefix", "former"]):
            optical.main()
    if a.task == "verify":
        validate()


if __name__ == "__main__":
    main()
