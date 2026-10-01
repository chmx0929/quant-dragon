#!/usr/bin/env python3
"""消息面归一化 / 去重 / 追加落盘工具。

用途:把多个数据源抓到的政策、快讯、公告、热门事件,统一成同一结构后
按天追加写入 jsonl,自动按 dedup_key 去重(重复采集不会产生重复行)。

用法:
    python merge_news.py --input raw.json
    python merge_news.py --input raw.json --date 2026-09-30
    python merge_news.py --input raw.json --date 2026-09-30 --out-dir /path/to/news

输入(raw.json):JSON 数组,每个元素至少包含:
    {
      "source":   "tushare.cctv_news",     # 数据源标识
      "ts":       "20260929",               # 发布/交易日,支持 YYYYMMDD、unix 秒、ISO
      "title":    "我国将对居民购房实施贷款贴息",
      "content":  "……",
      "category": "policy",                 # policy|flash|announcement|hot|research
      "tags":     ["房地产", "政策"],
      "url":      null,
      "id":       null                       # 源自带 ID 可填,用于精确去重
    }

输出:
    <out-dir>/news_<date>.jsonl  (追加,UTF-8,每行一条)
    stdout 打印统计 JSON: {"total":N,"new":N,"dup":N,"file":"...","by_category":{...}}
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import NEWS_DIR  # noqa: E402

VALID_CATEGORIES = {"policy", "flash", "announcement", "hot", "research"}


def norm_ts(value) -> str:
    """把各种时间写法归一化为 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS。"""
    if value is None or value == "":
        return ""
    s = str(value).strip()
    # YYYYMMDD
    if s.isdigit() and len(s) == 8:
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    # unix 秒 / 毫秒
    if s.isdigit() and len(s) in (10, 13):
        sec = int(s[:10])
        try:
            return datetime.fromtimestamp(sec).strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, OSError, ValueError):
            return s
    return s


def dedup_key(rec: dict) -> str:
    if rec.get("id"):
        return str(rec["id"])
    payload = "|".join(
        [
            str(rec.get("source", "")),
            str(rec.get("ts", "")),
            str(rec.get("title", "")).strip(),
            str(rec.get("content", "")).strip()[:80],
        ]
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:20]


def normalize(raw: dict) -> dict:
    category = str(raw.get("category") or "flash").strip().lower()
    if category not in VALID_CATEGORIES:
        category = "flash"
    tags = raw.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.replace("、", ",").split(",") if t.strip()]
    rec = {
        "source": str(raw.get("source") or "unknown"),
        "ts": norm_ts(raw.get("ts")),
        "category": category,
        "title": str(raw.get("title") or "").strip(),
        "content": str(raw.get("content") or "").strip(),
        "tags": list(tags),
        "url": raw.get("url") or None,
    }
    rec["dedup_key"] = dedup_key({**rec, "id": raw.get("id")})
    rec["ingested_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return rec


def load_existing_keys(path: Path) -> set[str]:
    keys: set[str] = set()
    if not path.exists():
        return keys
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                keys.add(json.loads(line)["dedup_key"])
            except (json.JSONDecodeError, KeyError):
                continue
    return keys


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, type=Path, help="原始 JSON 数组文件")
    # ★ 2026-10-01：原先默认值是绝对路径 "E:/quant-dragon/data/news" ——
    #   换机器 / 换目录就会静默写到一个不存在（或别人家）的位置。
    #   改用 config.settings.NEWS_DIR（全项目唯一真相）。
    ap.add_argument("--out-dir", default=str(NEWS_DIR), type=Path)
    ap.add_argument("--date", default=None, help="落盘文件日期,默认取今天")
    args = ap.parse_args()

    day = args.date or datetime.now().strftime("%Y-%m-%d")
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"news_{day}.jsonl"

    raw_items = json.loads(args.input.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        print(json.dumps({"error": "input must be a JSON array"}, ensure_ascii=False))
        return 2

    existing = load_existing_keys(out_file)
    new_records: list[dict] = []
    dup = 0
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        rec = normalize(item)
        if not rec["title"] and not rec["content"]:
            continue
        if rec["dedup_key"] in existing:
            dup += 1
            continue
        existing.add(rec["dedup_key"])
        new_records.append(rec)

    if new_records:
        with out_file.open("a", encoding="utf-8") as fh:
            for rec in new_records:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    by_category: dict[str, int] = {}
    for rec in new_records:
        by_category[rec["category"]] = by_category.get(rec["category"], 0) + 1

    print(
        json.dumps(
            {
                "total": len(raw_items),
                "new": len(new_records),
                "dup": dup,
                "file": str(out_file).replace("\\", "/"),
                "by_category": by_category,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
