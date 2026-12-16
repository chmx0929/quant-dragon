"""补查解除限售条件原文。重定向仅接受同发行人、同日、同一完整标题。"""

from hashlib import sha256
from types import SimpleNamespace
from time import sleep
import argparse
import json
import re
import sys

import pandas as pd
import requests
from . import event_docs as docs, optical, approval_docs as ad
from .common import dump, table, init, digest
from ..settings import require, OUT

ROOT = docs.DIR / "conditions_review"
INDEX = "https://www.cninfo.com.cn/new/hisAnnouncement/query"


def clean(x):
    return re.sub("[\\s　]+", "", re.sub(r"</?em>", "", str(x)))


def redirect(x):
    symbol = x.code.split(".")[0]
    date = pd.to_datetime(str(x.disclosed), format="%Y%m%d").strftime("%Y-%m-%d")
    target = ROOT / (x.key + ".json")
    if target.exists():
        info = json.loads(target.read_bytes())
    else:
        ROOT.mkdir(exist_ok=True, parents=True)
        head = x.title.split("（")[0]
        name = head.split("股份有限")[0][:4]
        candidates = []
        for search in dict.fromkeys([name, symbol, x.title[:8]]):
            args = dict(
                pageNum=1,
                pageSize=50,
                column="szse" if x.code.endswith("SZ") else "sse",
                tabName="fulltext",
                plate="",
                stock="",
                searchkey=search,
                secid="",
                category="",
                trade="",
                seDate=date + "~" + date,
                sortName="",
                sortType="",
                isHLtitle="true",
            )
            req = requests.post(
                INDEX,
                data=args,
                timeout=(10, 35),
                headers={"Referer": "https://www.cninfo.com.cn/"},
            )
            req.raise_for_status()
            rows = req.json().get("announcements") or []
            candidates = [
                w
                for w in rows
                if str(w["secCode"]) == symbol
                and clean(w["announcementTitle"]) == clean(x.title)
                and (w["adjunctUrl"] or "").startswith("finalpage/" + date + "/")
            ]
            if candidates:
                break
            sleep(1.0)
        if len(candidates) != 1:
            return None
        chosen = candidates[0]
        info = dict(
            symbol=symbol,
            title=clean(chosen["announcementTitle"]),
            date=date,
            adjunct=chosen["adjunctUrl"],
            source=INDEX,
        )
        dump(target, info)
    require(
        info["symbol"] == symbol
        and clean(x.title) == info["title"]
        and info["date"] == date,
        "替代原文不是同一公告",
    )
    uri = "https://static.cninfo.com.cn/" + info["adjunct"]
    require(
        docs.ALLOWED.fullmatch(uri) and uri.split("/")[-2] == date, "来源或日期不符"
    )
    token = sha256(uri.encode()).hexdigest()[:20]
    source = docs.retrieve(SimpleNamespace(url=uri, key=token))
    source.update(path=uri.rsplit("/", 1)[-1].upper(), url=uri)
    out = docs.decode(source)
    require("error" not in out, "替代原件不可读")
    return SimpleNamespace(**out, error="")


def resolve(x):
    row = x
    if x.error not in ("", "image"):
        row = redirect(x)
    if row is None:
        return dict(
            key=x.key,
            method="缺原文",
            valid=0,
            negative=0,
            code_in_pdf=False,
            source=x.url,
            pages=0,
            hash="",
        )
    pages, kind = optical.text(row)
    if row.key != x.key:
        kind = "同名同日补件"
    match, mixed = ad.inspect(pages)
    return dict(
        key=x.key,
        method=kind,
        valid=match,
        negative=mixed,
        code_in_pdf=x.code[:6] in "".join(pages),
        source=row.url,
        pages=len(pages),
        hash=row.sha,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--progress", action="store_true")
    options = cli.parse_args()
    init()
    sys.path.append(str(OUT / "reader_more"))
    name = "conditions_progress.csv" if options.progress else "conditions.csv"
    file = docs.DIR / name
    data = pd.read_csv(file, dtype=str, keep_default_na=False)
    if options.progress:
        data = data.merge(
            ad.catalogue()[["key", "code", "title", "url", "disclosed"]],
            on="key",
            validate="one_to_one",
        )
        data = data[data.error.ne("")]
    else:
        require(
            json.loads(file.with_suffix(".json").read_bytes())["sha"] == digest(file),
            "条件公告版本有变化",
        )
    checked = pd.DataFrame([resolve(r) for r in data.itertuples()])
    out = data[["key", "code", "title", "disclosed", "url"]].merge(
        checked, on="key", validate="one_to_one"
    )
    target = ROOT / ("progress.csv" if options.progress else "summary.csv")
    table(target, out)
    record = dict(
        n=len(out),
        methods=out.method.value_counts().to_dict(),
        found=int(out.valid.gt(0).sum()),
        without_marker=int(out.valid.eq(0).sum()),
        mixed=int(out.negative.gt(0).sum()),
        sha=digest(target),
    )
    dump(target.with_suffix(".json"), record)
    print(record, flush=True)


if __name__ == "__main__":
    main()
