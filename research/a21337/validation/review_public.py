"""Collect selected official notices for manual review. Never clears any restriction.

Only reads document identifiers from the prepared CNINFO catalogues. Temporary
text and binaries stay outside version control. A text extraction failure or
an unsearchable scan always requires separate examination.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TEMP = ROOT / "tmp/pdfs/market_validation_20261217"
FOLDER = ROOT / "artifacts/a21337_validation_20261217/cninfo/papers"
PUBLIC = re.compile(
    r"https://static\.cninfo\.com\.cn/finalpage/\d{4}-\d{2}-\d{2}/(\d+)\.[Pp][Dd][Ff]"
)


def read(file):
    return json.loads(file.read_bytes())


def put(file, content):
    file.write_text(json.dumps(content, ensure_ascii=False, indent=1), encoding="utf8")


def collect(aid, url):
    import pypdfium2 as pdf

    match = PUBLIC.fullmatch(url)
    if not match or match[1] != aid:
        raise ValueError("unexpected source or notice id")
    TEMP.mkdir(parents=True, exist_ok=True)
    file = TEMP / (aid + ".pdf")
    saved = TEMP / (aid + ".json")
    if not file.exists():
        with urlopen(url, timeout=16) as reply:
            if urlsplit(reply.geturl()).netloc != "static.cninfo.com.cn":
                raise ValueError("unexpected document host")
            raw = reply.read(12000000)
        if len(raw) >= 12000000 or not raw.startswith(b"%PDF"):
            raise ValueError("document inaccessible or too large for preview")
        file.write_bytes(raw)
    sha = hashlib.sha256(file.read_bytes()).hexdigest()
    if saved.exists():
        pages = read(saved)
    else:
        pages = []
        with pdf.PdfDocument(file) as book:
            for k in range(min(len(book), 20)):
                page = book[k]
                text = page.get_textpage()
                try:
                    pages.append(re.sub(r"\s+", "", text.get_text_bounded()))
                finally:
                    text.close()
                    page.close()
        put(saved, pages)
    return dict(sha256=sha, chars=sum(map(len, pages)), extracted_pages=len(pages))


def run(name):
    import pypdfium2  # noqa: F401  Fail fast if the optional PDF reader is absent.

    papers = read(FOLDER / (name + ".json"))
    closure = defaultdict(list)
    for item in papers.values():
        if item["role"] == "finish":
            closure[item["code"]].append(item["day"])
    last = 0
    review = {}
    bad = 0
    items = sorted(papers.items(), key=lambda kv: (kv[1]["role"], kv[1]["day"], kv[0]))
    for aid, item in items:
        if item["role"] == "start" and not any(
            d >= item["day"] for d in closure[item["code"]]
        ):
            continue
        try:
            if not (TEMP / (aid + ".pdf")).is_file():
                time.sleep(max(0, last + 1.23 - time.monotonic()))
                last = time.monotonic()
            review[aid] = collect(aid, item["url"])
        except Exception as err:
            if isinstance(err, HTTPError) and err.code in (401, 403, 429):
                raise
            print("unavailable", aid, type(err).__name__, flush=True)
            review[aid] = dict(missing=True)
            bad += 1
            if bad > 18:
                raise
    put(FOLDER / ("checks_" + name + ".json"), review)
    print(name, len(review), "missing", bad, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "name", choices=("candidates", "other", "references", "orders", "order_windows")
    )
    run(parser.parse_args().name)
