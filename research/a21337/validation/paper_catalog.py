"""Prepare a metadata-only list of potentially relevant primary documents.

Only the original announcement site is accepted. Previously verified text
is reused. The list is for reading and cannot unblock a stock automatically.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path
import re

import pandas as pd

from research.p01.business_grid.discovery import event_checks, regulatory
from . import case_sources, notice_index as cn, source_union as union
from .data import read, put

FOLDER = cn.HOME / "papers"
PUBLIC = re.compile(
    r"https://static\.cninfo\.com\.cn/finalpage/\d{4}-\d{2}-\d{2}/(\d+)\.[Pp][Dd][Ff]"
)
EXCLUDE = re.compile(
    "受处罚情况|最近[三五两二345]年|核查意见|法律意见书|近三年|事先告知书|未受|环境保护|环保部|消防|市场监督管理|海关|行政复议|公安|仲裁|生态环境"
)


def references():
    q = pd.read_csv(
        event_checks.DIR / "cases_verified/instruments.csv",
        dtype=str,
        keep_default_na=False,
    )
    idx = {(r.code, Path(r.url).stem) for r in q.itertuples() if r.url}
    items = {}
    for row in cn.load("case").itertuples():
        if (
            row.kind != "case"
            or (row.code, row.aid) in idx
            or union.excluded(row.title)
        ):
            continue
        x = union.event(row.code, row.date, row.title, "", "cninfo", cn.URL + row.file)
        items[row.aid] = x
    for path in sorted(case_sources.HOME.glob("*.json")):
        info = read(path)
        for d, _, title, url in info["entries"]:
            if [d, title] not in info["queries"] or union.excluded(title):
                continue
            items[Path(url).stem] = union.event(
                info["code"], d, title, "", "issuer", url
            )
    return pd.DataFrame(list(items.values()))


def catalog(partial=False):
    data = (
        references()
        if partial
        else pd.read_csv(
            union.ROOT / "additional.csv", dtype=str, keep_default_na=False
        )
    )
    opened = defaultdict(list)
    files = {}

    def include(code, day, title, url, role, source, doc=None):
        matched = PUBLIC.fullmatch(url)
        if not matched:
            return
        aid = matched[1]
        record = dict(
            code=code, day=day, title=title.strip(), url=url, role=role, source=source
        )
        if doc is not None:
            record.update(local_key=doc.key, local_sha=doc.sha, error=doc.error)
        if role == "start":
            opened[code].append(day)
        elif code not in opened or min(opened[code]) > day:
            return
        if aid not in files or (role == "start" and files[aid]["role"] != "start"):
            files[aid] = record

    index = {}
    for path in sorted(case_sources.HOME.glob("*.json")):
        z = read(path)
        for d, _, title, ref in z["entries"]:
            index[z["code"], d, title.strip()] = ref
    for item in data.itertuples():
        key = item.code, item.day, item.title
        url = item.url or index.get(key, "")
        include(*key, url, "start", item.origin)
    originals = regulatory.vesting.read_documents("verified")
    for x in originals[originals.purpose.eq("case")].itertuples():
        title = x.title
        if case_sources.CLEAR.search(title) and not EXCLUDE.search(title):
            include(
                x.ts_code,
                x.ann_date,
                title,
                x.url.replace("http://", "https://"),
                "finish",
                "project",
                x,
            )
    for (code, d, title), url in index.items():
        if case_sources.CLEAR.search(title) and not case_sources.IRRELEVANT.search(
            title
        ):
            include(code, d, title, url, "finish", "issuer")
    if (cn.HOME / "proof.json").exists():
        for r in cn.load("proof").itertuples():
            if case_sources.CLEAR.search(r.title) and not EXCLUDE.search(r.title):
                include(r.code, r.date, r.title, cn.URL + r.file, "finish", "cninfo")
    FOLDER.mkdir(exist_ok=True, parents=True)
    name = "candidates" if partial else "references"
    put(FOLDER / (name + ".json"), files)
    summary = (
        pd.DataFrame.from_dict(files, orient="index").groupby(["role", "source"]).size()
    )
    print(summary.to_string(), flush=True)
    return files


def local(papers, dest):
    import json

    for aid, item in papers.items():
        path = dest / (aid + ".json")
        if path.exists() or "local_key" not in item:
            continue
        from types import SimpleNamespace

        proxy = SimpleNamespace(
            key=item["local_key"], sha=item["local_sha"], error=item["error"]
        )
        pages, _ = regulatory.optical.text(proxy)
        if pages:
            values = [re.sub(r"\s+", "", v) for v in pages]
            path.write_text(json.dumps(values, ensure_ascii=False), encoding="utf8")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--partial", action="store_true")
    cli.add_argument("--copy-local", action="store_true")
    args = cli.parse_args()
    files = catalog(args.partial)
    if args.copy_local:
        folder = Path("tmp/pdfs/market_validation_20261217")
        assert folder.is_dir()
        local(files, folder)
