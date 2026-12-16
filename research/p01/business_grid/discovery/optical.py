"""离线识别无法提取文字的公告。保留每页字符数、置信度和与原件的对应关系。"""

import argparse
import gzip
import json
import re
import sys
import time
import unicodedata
import numpy as np
import pandas as pd
from . import event_docs as docs
from .common import digest, dump, init, table
from ..settings import require, OUT

DIR = docs.DIR / "optical"


def path(key):
    return DIR / (key + ".gz")


def read(key, sha):
    obj = json.loads(gzip.decompress(path(key).read_bytes()))
    require(obj["sha"] == sha and obj["key"] == key, "文字识别结果与公告原件不同")
    return obj


def info(row, engine):
    import pypdfium2 as pdf

    dest = path(row.key)
    if dest.is_file():
        return read(row.key, row.sha)
    src = docs.DIR / "originals" / row.path
    require(digest(src) == row.sha, "扫描文件变更")
    pages = []
    stats = []
    with pdf.PdfDocument(src) as book:
        for p, page in enumerate(book, 1):
            height = max(page.get_height(), page.get_width())
            img = page.render(scale=min(2.0, 1840 / height))
            try:
                data = np.asarray(img.to_pil().convert("RGB"))[:, :, ::-1].copy()
                lines, _ = engine(data)
                lines = lines or []
                text = "".join(x[1] for x in lines)
                text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))
                stats.append(
                    dict(
                        page=p,
                        letters=len(text),
                        lines=len(lines),
                        mean=float(np.mean([float(x[2]) for x in lines]))
                        if lines
                        else 0.0,
                    )
                )
                pages.append(text)
            finally:
                img.close()
                page.close()
    obj = dict(sha=row.sha, key=row.key, pages=pages, stats=stats)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_suffix(".writing")
    temp.write_bytes(
        gzip.compress(json.dumps(obj, ensure_ascii=False).encode(), compresslevel=2)
    )
    temp.replace(dest)
    return obj


def text(row):
    if getattr(row, "error", "") == "":
        return docs.read(row.key, row.sha), "文字"
    if row.error == "image" and path(row.key).is_file():
        value = read(row.key, row.sha)
        good = [q for q in value["stats"] if q["mean"] >= 0.75 and q["letters"] > 20]
        if good:
            pages = [
                x if i["mean"] >= 0.75 else ""
                for x, i in zip(value["pages"], value["stats"], strict=True)
            ]
            return pages, "识别"
    return [], "无正文"


def main():
    from unittest.mock import patch
    import cv2
    from rapidocr_onnxruntime import RapidOCR, utils

    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--prefix",
        default="verified",
        choices=[
            "partial",
            "verified",
            "conditions",
            "issuance",
            "supplement",
            "release",
            "former",
        ],
    )
    cli.add_argument("--progress", action="store_true")
    opts = cli.parse_args()
    init()
    sys.path.append(str(OUT / "reader_more"))
    file = docs.DIR / (
        opts.prefix + ("_progress" if opts.progress else "_documents") + ".csv"
    )
    if opts.prefix == "conditions" and not opts.progress:
        file = docs.DIR / "conditions.csv"
    if opts.prefix == "issuance":
        file = (
            docs.DIR
            / "issue_dates"
            / ("progress.csv" if opts.progress else "documents.csv")
        )
    if opts.prefix in ("supplement", "release", "former"):
        file = (
            docs.DIR
            / "issue_dates"
            / opts.prefix
            / ("progress.csv" if opts.progress else "documents.csv")
        )
    q = pd.read_csv(file, dtype=str, keep_default_na=False)
    image = (
        q[q.error.eq("image")].drop_duplicates("key") if "error" in q else q.iloc[:0]
    )
    cv2.setNumThreads(1)
    options = utils.SessionOptions

    def local_options():
        state = options()
        state.intra_op_num_threads = 2
        state.inter_op_num_threads = 1
        return state

    with patch.object(utils, "SessionOptions", local_options):
        engine = RapidOCR()
    rows = []
    begin = time.perf_counter()
    for x in image.itertuples():
        data = info(x, engine)
        print(
            x.key,
            len(data["pages"]),
            sum(map(len, data["pages"])),
            round(time.perf_counter() - begin, 1),
            flush=True,
        )
        rows.extend(dict(key=x.key, **s) for s in data["stats"])
    target = DIR / (opts.prefix + ("_progress" if opts.progress else "") + ".csv")
    table(
        target, pd.DataFrame(rows, columns=["key", "page", "letters", "lines", "mean"])
    )
    dump(
        target.with_suffix(".json"),
        dict(files=len(image), pages=len(rows), sha=digest(target)),
    )


if __name__ == "__main__":
    main()
