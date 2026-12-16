"""逐一记录无法下载公告的同日、同主体、同标题的公开备份。原记录不覆盖。"""

import argparse
import pandas as pd

from . import event_docs as docs, issue_docs, issue_extra, nested, release_source
from .common import init, table, dump, digest
from ..settings import require

DIR = issue_docs.DIR / "gaps"
SOURCES = {
    "issued": (issue_docs.DIR, "checked"),
    "extra": (issue_extra.DIR, "checked"),
    "release": (release_source.DIR, "verified"),
}


def links(z):
    keys = ["ts_code", "ann_date", "title"]
    unknown = z[z.method.eq("无正文")]
    trusted = z[
        z.trusted.eq("True")
        & z.method.isin(["文字", "识别"])
        & z.sha.ne("")
        & z.text_sha.ne("")
    ]
    fields = keys + ["rec_time", "key", "url", "sha", "method", "text_sha", "path"]
    records = unknown[fields].merge(
        trusted[fields], on=keys, how="left", suffixes=("_missing", "_readable")
    )
    records["covered"] = records.key_readable.notna()
    records["same_time"] = (
        records.rec_time_missing.eq(records.rec_time_readable) & records.covered
    )
    return records


def audit(kind):
    p, child = SOURCES[kind]
    f = nested.read(p / child, "documents.csv")
    z = pd.read_csv(f, dtype=str, keep_default_na=False)
    q = links(z)
    for x in q[q.covered].itertuples():
        require(
            digest(docs.DIR / "originals" / x.path_readable) == x.sha_readable
            and x.key_readable != x.key_missing,
            "同名可用文件无法确认",
        )
    result = q.groupby("key_missing").agg(
        covered=("covered", "any"), same_time=("same_time", "any")
    )
    root = DIR / kind
    table(root / "unread.csv", q)
    status = dict(
        items=len(z),
        missing=len(result),
        matched=int(result.covered.sum()),
        same_time=int(result.same_time.sum()),
    )
    dump(
        root / "audit.json",
        dict(
            **status,
            source=digest(f),
            files={"unread.csv": digest(root / "unread.csv")},
        ),
    )
    print(kind, status, flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("mode", choices=tuple(SOURCES), nargs="+")
    args = cli.parse_args()
    init()
    for k in args.mode:
        audit(k)


if __name__ == "__main__":
    main()
