"""逐份检查发行公告原件。单独读取超长文件，保留原始错误与替代文本来源。"""

import argparse
import gzip
import json
import re
import sys
import unicodedata

import pandas as pd
from . import (
    event_docs as docs,
    issue_docs as ids,
    issue_extra as more,
    issue_terms as terms,
    nested,
    optical,
)
from .common import init, table, digest, dump
from ..settings import OUT, require


def large(x):
    import pypdfium2 as pdf

    source = docs.DIR / "originals" / x.path
    require(digest(source) == x.sha, "原始文件校验失败")
    body = []
    with pdf.PdfDocument(source) as report:
        require(300 < len(report) <= 1500, "不是超长公告")
        for p in report:
            page = p.get_textpage()
            try:
                plain = unicodedata.normalize("NFKC", page.get_text_bounded())
                body.append(re.sub(r"\s+", "", plain))
            finally:
                page.close()
                p.close()
    item = docs.DIR / "texts" / (x.key + ".gz")
    if item.exists():
        require(docs.read(x.key, x.sha) == body, "长文件解码内容变更")
    else:
        item.write_bytes(
            gzip.compress(
                json.dumps(dict(sha=x.sha, pages=body), ensure_ascii=False).encode(),
                compresslevel=2,
            )
        )
    return len(body), sum(map(len, body))


def verify(q):
    out = q.copy()
    out["capture_error"] = q.error
    for x in (
        q[q.error.eq("ValueError") & q.sha.ne("")].drop_duplicates("key").itertuples()
    ):
        size, chars = large(x)
        where = out.key == x.key
        out.loc[where, ["pages", "chars", "error"]] = [
            str(size),
            str(chars),
            "image" if chars < 80 else "",
        ]
    checks = []
    for x in out.drop_duplicates("key").itertuples():
        path = docs.DIR / "originals" / x.path
        trusted = bool(x.sha) and path.is_file() and digest(path) == x.sha
        if x.sha:
            require(trusted, "原件未能逐份校验")
        pages, method = optical.text(x)
        used = x.error == "image" and method == "识别"
        checkpath = (
            optical.path(x.key) if used else docs.DIR / "texts" / (x.key + ".gz")
        )
        checks.append(
            dict(
                key=x.key,
                method=method,
                trusted=trusted,
                text_sha=digest(checkpath) if pages else "",
                loc=len(pages),
                letters=sum(map(len, pages)),
                image=used,
                source=x.path,
            )
        )
    return out.merge(pd.DataFrame(checks), on="key", validate="many_to_one")


def read(folder, partial):
    if not partial:
        return pd.read_csv(
            nested.read(folder, "documents.csv"), dtype=str, keep_default_na=False
        )
    where = folder if folder == ids.DIR else folder / "source"
    return pd.read_csv(where / "titles.csv", dtype=str, keep_default_na=False).merge(
        pd.read_csv(folder / "progress.csv", dtype=str, keep_default_na=False),
        on="key",
        validate="many_to_one",
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--extra", action="store_true")
    cli.add_argument("--progress", action="store_true")
    args = cli.parse_args()
    init()
    sys.path.append(str(OUT / "reader_more"))
    parent = more.DIR if args.extra else ids.DIR
    data = read(parent, args.progress)
    if "error" not in data:
        data["error"] = ""
    if "purpose" not in data:
        data["purpose"] = "issued"
    root = parent / ("checking" if args.progress else "checked")
    report = verify(data)
    table(root / "documents.csv", report)
    z = report[report.method.eq("无正文")]
    table(root / "missing.csv", z)
    dump(
        root / "audit.json",
        dict(
            items=len(data),
            status=report.method.value_counts().to_dict(),
            unavailable=len(z),
            input=digest(
                parent / ("progress.csv" if args.progress else "documents.csv")
            ),
            files={k: digest(root / k) for k in ("documents.csv", "missing.csv")},
        ),
    )
    print(len(data), report.method.value_counts().to_dict(), len(z), flush=True)
    from ..peers import load_panel

    p = load_panel()[0]
    master = p.master["stocks"]
    del p
    target = root / "terms" if args.progress else parent / "terms"
    issuances = report[report.purpose.eq("issued")]
    if not issuances.empty:
        terms.calculate(issuances, master, target)


if __name__ == "__main__":
    main()
