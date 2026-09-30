#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""消息情报管道 —— 多源抓取 → 方向标注 → 去重 → 按天落盘。

在 scripts/merge_news.py 基础上补齐：
  1. 直接调用 datahub 适配器抓取（不再依赖外部 raw.json）
  2. 利好/利空方向标注（quant/news/sentiment.py）
  3. 采集留痕（logs/fetch_log.jsonl）

★★ 重要：本模块的输出目前**没有下游消费者**（2026-09-30 实证）
----------------------------------------------------------------
`data/news/news_<date>.jsonl` 是**只写不读**的：

  - 全项目搜索 `NEWS_DIR` / `news_*.jsonl` 的读取方，只有本模块与
    `scripts/merge_news.py`（同为写入方）。
  - 实证：把整个 `data/news/` 目录移走后重跑 `engine.theme_pick`，
    输出与有新闻时**逐位一致**。
  ⇒ **消息不参与选股、不参与题材阶段判定、不影响 playbook 推荐结果。**
  ⇒ 因此「非交易日拉到重大利好」**不会**改变推荐清单（见 2.10 的定时任务说明）。

那为什么要抓？两个理由，都不是"喂模型"：
  1. **tushare news 是滚动快讯接口，只能取最近约 18 小时窗口** ——
     不抓就永久丢失历史政策面，日后想接入时必须重新买数据；
  2. 人工审阅与事实闸门留痕（`daily_run` 会把条数记进 `reports/daily_<date>.json`）。

→ 若要让它真正影响推荐，正确做法是把
「题材名 → 该题材的 positive 高分消息条数」作为**过滤条件或排序键**
显式传进 `quant/screen/candidate.py::screen` ——
而不是让它停在 docstring 里（那是陷阱 124：文档声明了、代码没实现）。

用法
----
  # 实时全量抓取（政策 + 快讯），落盘到当天
  python -m quant.news.pipeline --mode live

  # 指定日期（回补）
  python -m quant.news.pipeline --mode live --date 2026-09-29

  # 只看抓取结果，不落盘
  python -m quant.news.pipeline --mode live --dry-run
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import LOG_DIR, NEWS_DIR  # noqa: E402
from quant.news.sentiment import label_policy_tools, score  # noqa: E402
from scripts import merge_news as mn  # noqa: E402


def _to_raw(rec, kpl_tools: bool = True) -> dict:
    """把 datahub.Record 转成 merge_news 的输入格式，并补方向标注。"""
    text = f"{rec.title} {rec.content[:400]}"
    sc, direction = score(text)
    tags = list(rec.tags)
    if kpl_tools:
        tags += [f"工具:{t}" for t in label_policy_tools(text)]
    # Record.sentiment 若已由通道给出（非中性）则尊重之，否则用本地判分
    final_dir = rec.sentiment if rec.sentiment != "neutral" else direction
    return {
        "source": f"{rec.source}.{rec.category}",
        "ts": rec.publish_ts or "",
        "title": rec.title,
        "content": rec.content,
        "category": rec.category,
        "tags": tags,
        "url": rec.url or None,
        "id": rec.raw_id or None,
        # 扩展字段，merge_news.normalize 会保留在 rec 里吗？不会——故这里写进 content 附加
        "sentiment": final_dir,
        "sentiment_score": sc,
    }


def fetch_live(date: str | None = None, channels: tuple[str, ...] = ("tushare",)) -> list[dict]:
    """从各通道抓取消息，返回 merge_news 可消费的 raw 列表。"""
    raws: list[dict] = []

    if "tushare" in channels:
        from datahub.adapters.tushare_adapter import TushareAdapter
        ts = TushareAdapter()
        # 政策：新闻联播 + 长篇通讯
        # ★ 注意：date 可能是 "2026-09-30"（外部调用习惯）或 "20260930"（tushare 口径），
        #    统一归一化为纯数字串后再传给 tushare 接口，否则会拼出 "2026--0-9-30" 非法日期。
        if date:
            td = str(date).replace("-", "").strip()
            if len(td) == 8 and td.isdigit():
                for r in ts.fetch_policy_news(trade_date=td):
                    raws.append(_to_raw(r))
        # 快讯：滚动窗口
        for r in ts.fetch_flash_news():
            raws.append(_to_raw(r))
        print(f"[pipeline] tushare 抓取 {len(raws)} 条", file=sys.stderr)

    return raws


def _norm_day(value: str | None) -> str:
    """把 20260930 / 2026-09-30 / 2026/09/30 统一成 2026-09-30（落盘文件名口径）。

    ★ 修正：engine/daily_run.py 传进来的是 tushare 口径 "20260930"，而命令行习惯传
      "2026-09-30"，此前会落成两个不同文件（news_20260930.jsonl / news_2026-09-30.jsonl），
      两者的 dedup_key 集合互相隔离 → 同一批快讯被重复写进两个文件，也读不全。
    """
    raw = str(value or "").strip()
    digits = raw.replace("-", "").replace("/", "")
    if len(digits) == 8 and digits.isdigit():
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:]}"
    return raw


def run(date: str | None = None, dry_run: bool = False,
        channels: tuple[str, ...] = ("tushare",)) -> dict:
    day = _norm_day(date) or datetime.now().strftime("%Y-%m-%d")
    raw_items = fetch_live(date=date, channels=channels)

    out_dir = NEWS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"news_{day}.jsonl"

    existing = mn.load_existing_keys(out_file)
    new_records, dup = [], 0
    for item in raw_items:
        rec = mn.normalize(item)
        # 把方向标注从 raw 透传到落盘记录
        rec["sentiment"] = item.get("sentiment", "neutral")
        rec["sentiment_score"] = item.get("sentiment_score", 0.0)
        if not rec["title"] and not rec["content"]:
            continue
        if rec["dedup_key"] in existing:
            dup += 1
            continue
        existing.add(rec["dedup_key"])
        new_records.append(rec)

    if new_records and not dry_run:
        with out_file.open("a", encoding="utf-8") as fh:
            for rec in new_records:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    by_cat = Counter(r["category"] for r in new_records)
    by_dir = Counter(r["sentiment"] for r in new_records)

    summary = {
        "date": day,
        "total": len(raw_items),
        "new": len(new_records),
        "dup": dup,
        "dry_run": dry_run,
        "file": str(out_file).replace("\\", "/"),
        "by_category": dict(by_cat),
        "by_sentiment": dict(by_dir),
        "top_positive": [
            {"title": r["title"][:70], "score": r["sentiment_score"]}
            for r in sorted((x for x in new_records if x["sentiment"] == "positive"),
                            key=lambda x: -x["sentiment_score"])[:5]
        ],
        "top_negative": [
            {"title": r["title"][:70], "score": r["sentiment_score"]}
            for r in sorted((x for x in new_records if x["sentiment"] == "negative"),
                            key=lambda x: x["sentiment_score"])[:5]
        ],
    }

    # 采集留痕（★ dry-run 必须真的"不落盘"，此前仍会写一行日志）
    if not dry_run:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with (LOG_DIR / "fetch_log.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"),
                                 **{k: v for k, v in summary.items()
                                    if k not in ("top_positive", "top_negative")}},
                                ensure_ascii=False) + "\n")
    return summary


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="live", choices=["live"])
    ap.add_argument("--date", default=None, help="YYYY-MM-DD，默认今天")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--channels", default="tushare")
    args = ap.parse_args()

    chans = tuple(c.strip() for c in args.channels.split(",") if c.strip())
    s = run(date=args.date, dry_run=args.dry_run, channels=chans)
    print(json.dumps(s, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
