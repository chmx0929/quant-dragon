"""公司公告原件存证。限流保存公开资料，文字只作离线核对，不随结果分发。"""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import argparse
import gzip
import json
import re
import sys
import threading
import time
import unicodedata
import pandas as pd
import requests
from ..settings import require, OUT
from . import event_feed as ff
from .common import init, table, digest, dump

DIR = ff.DIR
LEGAL = r"立案|结案|处罚决定|不予.{0,3}处罚|立案调查|终止调查|不再调查|调查通知书|调查终结|撤案|调查结束|撤销调查"
OTHER = r"民事|刑事|司法|刑拘|公安|仲裁|法院|诉讼|海关|市场监督|环境|安全|消防|监管措施决定|关注|法律意见|提醒|申请书|情况说明|请示|律师事务所|信用评级|再审"
GRANT = r"限制性股票"
EXTRA = r"完成|结果|登记情况"
NO_GRANT = (
    r"法律|独立|顾问|注销|转让|行权|审计|意见|解除限售|解锁|提前终止|放弃|提示性说明"
    r"|业绩完成|审核报告|情况查询|查询结果|内幕信息|验资报告|股东大会|董事会决议|监事会决议"
    r"|激励计划.{0,4}股票期权(?:首次|预留|部分|预留部分)?授予(?:登记|结果)|授予股票期权登记"
)
ALLOWED = re.compile(
    r"https?://static\.cninfo\.com\.cn/finalpage/\d{4}-\d{2}-\d{2}/[\dA-Za-z_-]+\.pdf",
    re.I,
)
NEXT = 0.0
LOCK = threading.Lock()


def inventory(partial=False):
    source = DIR / "announcements"
    if partial:
        names = sorted(source.glob("*.json"))
    else:
        done = pd.read_csv(DIR / "full.csv")
        require("error" not in done and len(done) == 3371, "完整清单尚未通过")
        names = [source / (code + ".json") for code in done.code]
    parts = []
    for meta in names:
        path = meta.with_suffix(".parquet")
        x = json.loads(meta.read_bytes())
        require(x["sha"] == digest(path), "公告缓存变化")
        if x["k"]:
            parts.append(pd.read_parquet(path))
    return pd.concat(parts, ignore_index=True).drop_duplicates(
        ["ts_code", "ann_date", "title", "url"]
    )


def wanted(q):
    s = q.title.fillna("")
    legal = s.str.contains(LEGAL) & (
        ~s.str.contains(OTHER) | s.str.contains("证券监督|证监")
    )
    grant = s.str.contains(GRANT) & s.str.contains(EXTRA) & ~s.str.contains(NO_GRANT)
    take = q[legal | grant].copy()
    take["purpose"] = legal[take.index].map({True: "case", False: "grant"})
    take["key"] = take.url.fillna("").map(
        lambda s: sha256(str(s).replace("http://", "https://").encode()).hexdigest()[
            :20
        ]
    )
    require(take.groupby("key").url.nunique().le(1).all(), "公告地址冲突")
    return take.sort_values(["purpose", "ts_code", "ann_date", "url"])


def retrieve(row):
    global NEXT
    url = str(row.url).replace("http://", "https://")
    if not ALLOWED.fullmatch(url):
        return dict(key=row.key, error="unverified_url")
    files = DIR / "originals"
    files.mkdir(exist_ok=True, parents=True)
    local = files / url.rsplit("/", 1)[-1].upper()
    for attempt in range(4):
        if local.exists():
            return dict(key=row.key, sha=digest(local), size=local.stat().st_size)
        try:
            with LOCK:
                now = time.monotonic()
                at = max(now, NEXT)
                NEXT = at + 0.62
            time.sleep(max(0, at - now))
            r = requests.get(url, allow_redirects=False, timeout=(8, 35))
            if r.status_code == 404:
                return dict(key=row.key, error="missing")
            if r.status_code == 429:
                time.sleep(20)
            require(
                r.status_code == 200 and r.content.startswith(b"%PDF"), "文件格式变化"
            )
            tmp = local.with_suffix(".download")
            tmp.write_bytes(r.content)
            tmp.replace(local)
            return dict(key=row.key, sha=digest(local), size=local.stat().st_size)
        except Exception as ex:
            if attempt == 3:
                return dict(key=row.key, error=type(ex).__name__)
            time.sleep(2**attempt)
    raise AssertionError


def parse(path):
    import pypdfium2 as pdf

    with pdf.PdfDocument(path) as doc:
        require(0 < len(doc) <= 300, "页数异常")
        pages = []
        for page in doc:
            s = page.get_textpage()
            try:
                t = unicodedata.normalize("NFKC", s.get_text_bounded())
                pages.append(re.sub(r"\s+", "", t))
            finally:
                s.close()
                page.close()
    return pages


def decode(row):
    if "sha" not in row:
        return row
    dest = DIR / "texts" / (row["key"] + ".gz")
    dest.parent.mkdir(exist_ok=True, parents=True)
    try:
        if dest.exists():
            pages = read(row["key"], row["sha"])
        else:
            pages = parse(DIR / "originals" / row["path"])
            obj = dict(sha=row["sha"], pages=pages)
            tmp = dest.with_suffix(".work")
            tmp.write_bytes(
                gzip.compress(
                    json.dumps(obj, ensure_ascii=False).encode(), compresslevel=2
                )
            )
            tmp.replace(dest)
        row["pages"] = len(pages)
        row["chars"] = sum(map(len, pages))
        if row["chars"] < 80:
            row["error"] = "image"
    except Exception as ex:
        row["error"] = type(ex).__name__
    return row


def read(key, sha):
    content = json.loads(gzip.decompress((DIR / "texts" / (key + ".gz")).read_bytes()))
    require(sha == content["sha"], "解析文件版本不同")
    return content["pages"]


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--partial", action="store_true")
    opt = cli.parse_args()
    init()
    sys.path.append(str(OUT / "reader_more"))
    records = inventory(opt.partial)
    candidates = wanted(records)
    selected = candidates.drop_duplicates("key")
    prefix = "partial" if opt.partial else "verified"
    print(candidates.groupby("purpose").size().to_dict(), len(selected), flush=True)
    rows = []
    start = time.monotonic()
    with ThreadPoolExecutor(3) as ex:
        # PDFium 只在主线程执行，下载可并行。
        for i, (row, blob) in enumerate(
            zip(
                selected.itertuples(),
                ex.map(retrieve, selected.itertuples()),
                strict=True,
            ),
            1,
        ):
            blob["path"] = str(row.url).rsplit("/", 1)[-1].upper()
            rows.append(decode(blob))
            if i % 100 == 0 or i == len(selected):
                print(
                    i,
                    len(selected),
                    sum("error" in x for x in rows),
                    round(time.monotonic() - start, 1),
                    flush=True,
                )
                table(DIR / (prefix + "_progress.csv"), pd.DataFrame(rows))
    merged = candidates.merge(pd.DataFrame(rows), on="key", validate="many_to_one")
    table(DIR / (prefix + "_documents.csv"), merged)
    dump(
        DIR / (prefix + "_manifest.json"),
        dict(
            input=len(records),
            reviews=len(merged),
            errors=int(sum("error" in x for x in rows)),
            sha=digest(DIR / (prefix + "_documents.csv")),
        ),
    )


if __name__ == "__main__":
    main()
