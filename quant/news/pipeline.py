#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""消息情报管道 —— 多源抓取 → 方向标注 → 去重 → 按天落盘。

在 scripts/merge_news.py 基础上补齐：
  1. 直接调用 datahub 适配器抓取（不再依赖外部 raw.json）
  2. 利好/利空方向标注（quant/news/sentiment.py）
  3. 采集留痕（logs/fetch_log.jsonl）

★★ 下游消费者（2026-09-30 起已接通）
------------------------------------
`data/news/news_<date>.jsonl` **不再是只写不读**。2026-09-30 补上了「消息 → 题材」映射层：

    data/news/news_<date>.jsonl
        → quant/news/theme_map.py::build_map      （政策/利好 → 题材名）
        → engine/theme_pick.py::resolve_themes    （ladder ∪ 消息，分层确认）
        → candidate.screen / low_absorb           （题材内选股）
        → levels.plan                             （价位）
        → scripts/build_playbook.py               （交易计划书）

因此**非交易日/盘后拉到重大政策利好，会改变推荐清单** —— 这正是项目初衷
（因为政策或利好触发选股）。

改造前的状态（留档，便于理解为何要加这一层）
-------------------------------------------
在 2026-09-30 之前，本模块的输出**没有任何下游消费者**：
  - 全项目搜索 `NEWS_DIR` / `news_*.jsonl` 的读取方，只有本模块与
    `scripts/merge_news.py`（同为写入方）。
  - 实证：把整个 `data/news/` 目录移走后重跑 `engine.theme_pick`，
    输出与有新闻时**逐位一致**。
  ⇒ 当时「消息不参与选股、不参与题材阶段判定、不影响 playbook 推荐结果」。

抓取仍然必要（理由不变）
------------------------
  1. **tushare news 是滚动快讯接口，只能取最近约 18 小时窗口** ——
     不抓就永久丢失历史政策面，日后回补成本高；
  2. 人工审阅与事实闸门留痕（`daily_run` 会把条数记进 `reports/daily_<date>.json`）；
  3. **现在直接喂给 `theme_map` 做题材定位**。

⚠ 已知局限
----------
`data/news/` 目前只有 2026-09-29 / 09-30 两天 ⇒ 消息驱动的组合层增量
**尚无样本外验证**。详见 `scripts/backtest_news_driven.py` 的 limitations 字段。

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
from datahub.freeze import frozen_append_lines  # noqa: E402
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
        channels: tuple[str, ...] = ("tushare",),
        force_refreeze: bool = False) -> dict:
    """抓取 → 归一化 → 去重 → 按天追加落盘 `data/news/news_<ISO日期>.jsonl`。

    ★ 文件名用 **ISO**（`2026-09-30`）而不是 8 位 —— 与本项目其它产物命名不同，
      这是历史约定（`freeze.date_of()` 两种都认）。
    ★ 已封存（跨日）的文件**拒绝追加**，除非 `force_refreeze` —— 往历史文件补行
      等于改写历史输入，会让当日的题材映射与计划书随之变化。
    ★ `dry_run` 只抓不写；`channels` 限定数据源（默认仅 tushare）。
    """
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

    # ★ 内容冻结（2026-10-03）：已封存（跨日）的新闻文件**不允许再追加**。
    #   往 news_2026-09-30.jsonl 里补行 = 改写历史输入 —— 下游 theme_map 会据此
    #   重新映射题材、连带计划书改变（实测 13 只 → 14 只就是这么来的）。
    #   追加型产物的封存语义与整体重写不同，见 datahub/freeze 的说明。
    append_status, append_det = "same", {"appended": 0}
    if new_records and not dry_run:
        lines = [json.dumps(rec, ensure_ascii=False) + "\n" for rec in new_records]
        append_status, append_det = frozen_append_lines(
            out_file, lines, label="news",
            artifact_date=day.replace("-", ""), force=force_refreeze)

    by_cat = Counter(r["category"] for r in new_records)
    by_dir = Counter(r["sentiment"] for r in new_records)

    summary = {
        "date": day,
        "total": len(raw_items),
        "new": len(new_records),
        "dup": dup,
        "dry_run": dry_run,
        "file": str(out_file).replace("\\", "/"),
        "freeze": {"status": append_status, **append_det},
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
    """CLI：跑一轮消息采集（`--date` 默认今天 / `--dry-run` 不落盘 / `--channels` 选源）。"""
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="live", choices=["live"])
    ap.add_argument("--date", default=None, help="YYYY-MM-DD，默认今天")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--channels", default="tushare")
    ap.add_argument("--force-refreeze", action="store_true",
                    help="强制向已封存（跨日）的新闻文件追加（默认拒绝）")
    args = ap.parse_args()

    chans = tuple(c.strip() for c in args.channels.split(",") if c.strip())
    s = run(date=args.date, dry_run=args.dry_run, channels=chans,
            force_refreeze=args.force_refreeze)
    print(json.dumps(s, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
