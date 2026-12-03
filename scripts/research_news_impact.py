#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""新闻影响力排序 vs 现口径（插入顺序/条数）对照（2026-11-17）。

背景：resolve_themes 取 news_themes[:news_top]，而 news_themes 是 build_map 的 dict 插入顺序
（= 新闻文件里第一次出现的顺序），**既不是条数也不是重要性**。
本脚本对某日全部新闻做 LLM 影响力打分（polarity/materiality/freshness），
按 Σ polarity×conf×materiality×freshness/3 排题材，并对照现口径的前五。

用法：python scripts/research_news_impact.py --date 20261116 [--limit 600]
输出：data/backtest/news_impact_<date>.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from datahub import llm_impact  # noqa: E402


def load_titles(date: str, limit: int | None):
    iso = "%s-%s-%s" % (date[:4], date[4:6], date[6:])
    fp = ROOT / "data" / "news" / ("news_" + iso + ".jsonl")
    if not fp.exists():
        return [], fp
    out, seen = [], set()
    with fp.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            t = str(r.get("title") or "").strip()
            if len(t) < 10 or t in seen:
                continue
            seen.add(t)
            out.append(t)
            if limit and len(out) >= limit:
                break
    return out, fp


def latest_news_date() -> str:
    """取最新一份新闻文件的日期（YYYYMMDD）；没有则返回空串。"""
    files = sorted((ROOT / "data" / "news").glob("news_*.jsonl"))
    if not files:
        return ""
    return files[-1].name[5:15].replace("-", "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="YYYYMMDD；缺省取最新新闻文件日期")
    ap.add_argument("--limit", type=int, default=0, help="只打前 N 条（0=全量）")
    a = ap.parse_args()
    if not a.date:
        a.date = latest_news_date()
    if not a.date:
        print("找不到新闻文件", file=sys.stderr)
        return 2
    texts, fp = load_titles(a.date, a.limit or None)
    if not texts:
        print("无新闻文件或为空:", fp, file=sys.stderr)
        return 2
    print("标题", len(texts), "来自", fp.name)
    scored = llm_impact.score(texts)
    agg = llm_impact.theme_impact(scored, texts)
    ranked = sorted(agg.items(), key=lambda kv: -kv[1]["impact"])
    out = {"date": a.date, "n_texts": len(texts), "n_scored": len(scored),
           "generated_at": datetime.now().isoformat(timespec="seconds"),
           "top": [{"theme": k, **{kk: v[kk] for kk in ("impact", "n", "bull", "bear")},
                    "samples": v["top"]} for k, v in ranked[:25]],
           "focus": {k: {"impact": agg[k]["impact"], "n": agg[k]["n"], "samples": agg[k]["top"]}
                     for k in ("光刻机", "光刻胶", "半导体", "一带一路") if k in agg}}
    p = ROOT / "data" / "backtest" / ("news_impact_" + a.date + ".json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("影响力 Top15：")
    for i, (k, v) in enumerate(ranked[:15], 1):
        print("  %2d. %-14s 影响力 %7.2f  条数 %3d  利好 %3d 利空 %3d | %s" % (
              i, k, v["impact"], v["n"], v["bull"], v["bear"], (v["top"][0] if v["top"] else "")[:40]))
    for k in ("光刻机", "光刻胶"):
        if k in agg:
            rank = [kk for kk, _ in ranked].index(k) + 1
            print("  ★ %s 排名第 %d（影响力 %.2f，%d 条）" % (k, rank, agg[k]["impact"], agg[k]["n"]))
    print("OK", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())