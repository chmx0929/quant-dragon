"""核对解除限售条件公告正文。正文检查属于存证，不用于回填已发生的交易。"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import re
import sys
from time import perf_counter

import pandas as pd
from ..settings import OUT, require
from . import event_docs as docs, event_checks as ec, vesting
from .common import init, digest, dump, table


def catalogue():
    releases = ec.load("verified")
    q = releases[releases.kind == "条件"].copy()
    q["key"] = q.url.map(
        lambda s: hashlib.sha256(s.replace("http://", "https://").encode()).hexdigest()[
            :20
        ]
    )
    return q.sort_values(["code", "disclosed", "key"]).drop_duplicates("key")


def inspect(pages):
    good = re.compile(
        r"解除限售条件.{0,10}成就|解锁条件.{0,10}(?:成就|达成|满足)|满足.{0,8}解除限售条件|解除限售条件.{0,6}(?:达成|满足)|已符合.{0,10}解除限售条件|符合.{0,8}解锁条件|解锁条件.{0,7}具备"
    )
    no = re.compile(r"未达成|未满足|不符合|不满足|未成就|尚不具备|未能满足|未能成就")
    yes = negative = 0
    for i, page in enumerate(pages, 1):
        if not yes and any(not no.search(m[0]) for m in good.finditer(page)):
            yes = i
        if not negative and no.search(page):
            negative = i
    return yes, negative


def verify_duplicates():
    docs0 = vesting.read_documents("verified")
    fields = ["ts_code", "ann_date", "title", "purpose"]
    missing = docs0[~docs0.error.isin(["", "image"])]
    matches = missing.merge(
        docs0[docs0.error.eq("")],
        on=fields,
        suffixes=("_old", "_replacement"),
        how="left",
    )
    require(
        matches["key_replacement"].notna().all(), "有公告既无原件又无同日同名替代件"
    )
    info = []
    for x in matches.itertuples():
        pages = docs.read(x.key_replacement, x.sha_replacement)
        require(x.ts_code[:6] in "".join(pages), "替代件证券代码不符")
        info.append(
            dict(
                code=x.ts_code,
                title=x.title,
                stamp=x.ann_date,
                old=x.url_old,
                current=x.url_replacement,
                sha=x.sha_replacement,
                size=len(pages),
            )
        )
    table(docs.DIR / "matched_titles.csv", pd.DataFrame(info))
    return len(info)


def main():
    init()
    sys.path.append(str(OUT / "reader_more"))
    matched = verify_duplicates()
    q = catalogue()
    rows = []
    begin = perf_counter()
    target = docs.DIR / "conditions.csv"
    print("condition titles", len(q), "alternate originals", matched, flush=True)
    with ThreadPoolExecutor(3) as group:
        for i, (x, res) in enumerate(
            zip(q.itertuples(), group.map(docs.retrieve, q.itertuples()), strict=True),
            1,
        ):
            res["path"] = x.url.rsplit("/", 1)[1].upper()
            data = docs.decode(res)
            if data.get("error", "") == "":
                pages = docs.read(data["key"], data["sha"])
                data["evidence"], data["negative"] = inspect(pages)
                data["ticker"] = x.code[:6] in "".join(pages)
            rows.append(data)
            if i % 100 == 0 or i == len(q):
                print(
                    i,
                    len(q),
                    sum("error" in k for k in rows),
                    round(perf_counter() - begin, 1),
                    flush=True,
                )
                table(docs.DIR / "conditions_progress.csv", pd.DataFrame(rows))
    keep = q[["code", "title", "url", "key", "disclosed", "close_seen", "open_seen"]]
    frame = keep.merge(pd.DataFrame(rows), validate="one_to_one", on="key")
    table(target, frame)
    dump(
        target.with_suffix(".json"),
        dict(
            n=len(q),
            verified=int(frame.evidence.gt(0).sum()),
            mixed=int(frame.negative.gt(0).sum()),
            errors=sum("error" in k for k in rows),
            sha=digest(target),
            repair=matched,
        ),
    )


if __name__ == "__main__":
    main()
