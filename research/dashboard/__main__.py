"""在项目根目录运行 python -m research.dashboard，重建整个本地离线回测看板。"""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import time

from . import (
    accounts,
    catalog,
    events,
    external,
    hmq,
    legacy_models,
    live,
    p01,
    packs,
    role_lab,
    tables,
)
from .model import COLUMNS, GROUPS, MODES, OUT, ROOT, Book, digest, rel
from .core_prices import ACCOUNT_FIELDS
from research.concept_roles.compare import PERIODS as COST_PERIODS, SNAPSHOT, compare
from research.registry import DIRECTIONS

SITE = Path(__file__).resolve().parent
INDEX = OUT / "dashboard.html"
MANIFEST = OUT / "manifest.json"
TEMPLATE = SITE / "template.html"
ASSETS = [
    "ui.css",
    "app.js",
    "charts.js",
    "studies.js",
    "grids.js",
    "sections.js",
    "live.js",
    "query.js",
]
LOCAL = timezone(timedelta(hours=8))


def encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def embedded(data):
    """防止路径或研究标签脱离内嵌 JSON 元素。"""
    return (
        encode(data)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def packed(items):
    return base64.b64encode(
        gzip.compress(encode(items).encode(), compresslevel=5, mtime=0)
    ).decode()


def collect():
    b = Book()
    b.init_market()
    for module in (
        p01,
        hmq,
        accounts,
        events,
        external,
        legacy_models,
        role_lab,
        tables,
        catalog,
    ):
        module.add(b)
        print(
            f"{module.__name__} · 详情 {len(b.profiles)} · 表 {len(b.tables)} · 索引 {len(b.catalog)}",
            flush=True,
        )
    return b


def payload(b, large):
    ids = {p["id"] for p in b.profiles}
    for t in b.tables:
        if "ids" in t and (
            len(t["ids"]) != len(t["rows"]) or any(k and k not in ids for k in t["ids"])
        ):
            raise ValueError(f"参数表回放链接异常 {t['id']}")
        if "sources" in t and len(t["sources"]) != len(t["rows"]):
            raise ValueError(f"原表路径缺失 {t['id']}")
        if "sources" in t:
            b.links(t["sources"])
    for item in b.catalog:
        b.links([item[3], item[5]])
    if b.issues:
        raise ValueError(f"存在无法解析的来源 {b.issues[:4]}")
    uniform = {}
    if SNAPSHOT.is_dir():
        b.links([SNAPSHOT / f for f in ("net_nav.csv", "same_period.csv", "REPORT.md")])
        uniform = {period: compare(period) for period in COST_PERIODS}
    head = dict(
        groups=GROUPS,
        groupStatus={group: d.status for d in DIRECTIONS for group in d.groups},
        uniform=uniform,
        modes=MODES,
        columns=COLUMNS,
        inventoryFields=ACCOUNT_FIELDS,
        profiles=[],
        tables=[],
        packs=large,
        labels=dict(
            tags=accounts.TAGS, sources=accounts.SOURCES, periods=accounts.PERIODS
        ),
        index=list(b.sse.items()),
        live=live.data(),
        catalog=b.catalog,
        created=datetime.now(LOCAL).strftime("%Y-%m-%d %H:%M"),
        through=max(p["end"] for p in b.profiles),
    )
    blocks = {}
    listed = sorted(
        b.profiles,
        key=lambda p: (list(GROUPS).index(p["group"]), p["id"].startswith("gross-")),
    )
    for item in [*listed, *b.tables]:
        is_profile = "mode" in item
        keys = (
            ("dates", "nav", "rows", "realized", "inventory")
            if is_profile
            else ("rows", "ids", "sources")
        )
        meta = {k: v for k, v in item.items() if k not in keys}
        details = {k: v for k, v in item.items() if k in keys}
        if is_profile:
            meta["days"] = len(details["dates"])
            meta["hasRealized"] = "realized" in item
        else:
            meta["count"] = len(details["rows"])
        if meta["id"] in blocks:
            raise ValueError(meta["id"])
        head["profiles" if is_profile else "tables"].append(meta)
        blocks[meta["id"]] = packed(details)
    return head, blocks


def render(head, blocks):
    html = TEMPLATE.read_text("utf-8")
    tokens = {file: (SITE / file).read_text("utf-8") for file in ASSETS}
    tokens["HEAD"] = embedded(head)
    tokens["BLOCKS"] = embedded(blocks)
    return re.sub(r"@@([\w.]+)@@", lambda m: tokens[m.group(1)], html)


def atomic_text(path, text):
    part = path.with_suffix(path.suffix + ".part")
    try:
        part.write_text(text, encoding="utf-8", newline="\n")
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def publish(b, head, blocks):
    html = render(head, blocks)
    for pack in head["packs"]:
        b.evidence.add(rel(OUT / "packs" / (pack["name"] + ".json")))
    for path in SITE.iterdir():
        if path.suffix in {".py", ".html", ".css", ".js"}:
            b.evidence.add(rel(path))
    for path in [
        "config/fees.py",
        "engine/v7_universe.py",
        "research/registry.py",
        "research/concept_roles/compare.py",
        "research/subjective/corelab/common.py",
        "research/blogger/blogger_common.py",
        "scripts/v7_nav.py",
    ]:
        b.evidence.add(path)
    hashes = {p: digest(p) for p in sorted(b.evidence)}
    manifest = {
        "created": head["created"],
        "through": head["through"],
        "hashes": hashes,
        "profiles": [
            {
                k: p[k]
                for k in (
                    "id",
                    "group",
                    "title",
                    "mode",
                    "status",
                    "start",
                    "end",
                    "metrics",
                    "files",
                )
            }
            for p in head["profiles"]
        ],
        "tables": [
            {k: t[k] for k in ("id", "title", "count", "files")} for t in head["tables"]
        ],
        "packs": {
            p["name"]: dict(rows=p["count"], sha256=p["sha256"]) for p in head["packs"]
        },
        "catalog": len(head["catalog"]),
    }
    if not all(
        t in html for t in ['id="head-data"', 'id="trace-data"', 'id="query-worker"']
    ):
        raise ValueError("看板模板缺失")
    atomic_text(INDEX, html)
    manifest["html"] = digest(INDEX)
    atomic_text(MANIFEST, encode(manifest))
    print(f"{INDEX} · {INDEX.stat().st_size / 2**20:.1f} MiB · {len(hashes)} 份输入")


def verify():
    manifest = json.loads(MANIFEST.read_text("utf8"))
    files = dict(manifest["hashes"])
    files[rel(INDEX)] = manifest["html"]
    for name, data in manifest["packs"].items():
        files[rel(OUT / "packs" / (name + ".js"))] = data["sha256"]
    diffs = [
        p for p, sha in files.items() if not (ROOT / p).is_file() or digest(p) != sha
    ]
    if diffs:
        raise ValueError(
            f"输入或产物有变化，请重新生成看板。共 {len(diffs)} 项，前十项为 {diffs[:10]}"
        )
    print(
        f"已核对 {len(files)} 个指纹，{len(manifest['profiles'])} 个回放视图，{len(manifest['tables'])} 个内嵌参数表。"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="只检查已有看板、输入与数据包指纹，不改写文件",
    )
    args = parser.parse_args()
    if args.check:
        verify()
        return
    start = time.perf_counter()
    OUT.mkdir(parents=True, exist_ok=True)
    book = collect()
    large = packs.add(book, OUT / "packs")
    publish(book, *payload(book, large))
    print(f"生成用时 {time.perf_counter() - start:.1f} 秒")


if __name__ == "__main__":
    main()
