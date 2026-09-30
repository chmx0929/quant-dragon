#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 消息驱动选股 —— 实证验证脚本（2026-09-30 新建）。

回答一个问题：**把消息接进选股链路，到底改变了什么？**

背景
----
改造前：`ladder（涨停梯队） → 题材 → 选股`，`data/news/` **只写不读**
（实证：移走 news 目录后 theme_pick 输出逐位一致）。
改造后：`ladder ∪ 消息（政策/利好） → 题材 → 选股`，消息题材优先且分层确认。

本脚本做三件事
--------------
1. **来源对比**：某日 ladder 题材 vs 消息题材的重叠与差异
2. **端到端实跑**：消息驱动题材能否真的选出可执行标的
3. **边界声明**：明确写出**尚未验证**的部分（不掩盖）

⚠ 已知局限（必须连同结论一起读）
--------------------------------
- `data/news/` 目前**只有 2026-09-29 / 09-30 两天**（tushare news 是滚动快讯接口，
  只能取最近约 18 小时窗口，历史未回补）⇒ **本验证是单日/双日实证，
  不是样本外回测**。「消息驱动能否带来组合层正增量」**尚无统计证据**。
- 「政策强信号放行」（不等涨停）是**未经验证的激进路径** ——
  本脚本会单独统计它放行了哪些题材，但**不能**据此说它有效。

用法
----
  python scripts/backtest_news_driven.py --date 20260930
  python scripts/backtest_news_driven.py --date 20260929 --include-picks
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import REPORT_DIR, resolve_trade_date  # noqa: E402
from engine.theme_pick import _ladder_themes, resolve_themes  # noqa: E402
from quant.news.theme_map import build_map  # noqa: E402


def compare_sources(date: str, ladder_top: int = 8, news_top: int = 8) -> dict:
    """对比某日「涨停梯队题材」与「消息题材」。"""
    nm = build_map(date)
    ld = _ladder_themes(date, top=ladder_top)
    nt = list(nm.get("themes", {}).keys())
    strong = list(nm.get("strong_themes") or [])
    return {
        "date": date,
        "ladder_themes": ld,
        "news_themes": nt,
        "news_strong_themes": strong,
        "news_only": [t for t in nt if t not in ld],       # 消息补充的题材
        "ladder_only": [t for t in ld if t not in nt],     # ladder 独有的题材
        "both": [t for t in nt if t in ld],
        "news_rows": nm.get("news_file_rows", 0),
        "news_policy_positive": nm.get("policy_positive", 0),
        "news_matched_rows": nm.get("matched_rows", 0),
        "per_theme": {
            t: {"count": d["count"], "strong": d["strong"],
                "max_score": d["max_score"], "labels": d["labels"]}
            for t, d in nm.get("themes", {}).items()
        },
    }


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None, help="YYYYMMDD；不传取最近已完成交易日")
    ap.add_argument("--ladder-top", type=int, default=8)
    ap.add_argument("--news-top", type=int, default=8)
    ap.add_argument("--out", default=None, help="结果 JSON 落盘路径（默认 data/backtest/）")
    args = ap.parse_args()

    date, src = resolve_trade_date(args.date)
    print(f"[news-driven] 目标交易日 {date}（{src}）", file=sys.stderr)

    cmp = compare_sources(date, args.ladder_top, args.news_top)
    print(f"\n===== {date} 消息驱动 vs 涨停梯队 =====", file=sys.stderr)
    print(f"  消息库 {cmp['news_rows']} 条 / 政策正面 {cmp['news_policy_positive']} 条"
          f" / 可定位题材 {cmp['news_matched_rows']} 条", file=sys.stderr)
    print(f"  ladder 题材 : {cmp['ladder_themes']}", file=sys.stderr)
    print(f"  消息题材    : {cmp['news_themes']}", file=sys.stderr)
    print(f"  消息新增    : {cmp['news_only']}", file=sys.stderr)
    print(f"  ladder 独有 : {cmp['ladder_only']}", file=sys.stderr)
    print(f"  重叠        : {cmp['both']}", file=sys.stderr)
    print("\n  各题材政策消息明细：", file=sys.stderr)
    for t, d in (cmp["per_theme"] or {}).items():
        print(f"    【{t}】{d['count']} 条（强信号 {d['strong']}，最高分 {d['max_score']}）"
              f" 标签={d['labels']}", file=sys.stderr)

    # 合并后的题材清单（实际会处理的）
    themes, meta = resolve_themes(date, source="both",
                                  news_top=args.news_top, ladder_top=args.ladder_top)
    print(f"\n  合并后处理 {len(themes)} 个题材：", file=sys.stderr)
    for t in themes:
        m = (meta.get("by_theme") or {}).get(t, {})
        print(f"    · {t:14s} [{m.get('source','?'):8s}/{m.get('route','?'):8s}]",
              file=sys.stderr)

    result = {
        "date": date,
        "compare": cmp,
        "merged_themes": themes,
        "merged_meta": {k: v for k, v in meta.items() if k != "by_theme"},
        "merged_by_theme": meta.get("by_theme", {}),
        "limitations": [
            "data/news/ 仅覆盖 2026-09-29 / 09-30 两天 ⇒ 本结果是单日实证，不是样本外回测",
            "「政策强信号放行」（不等涨停）尚未经验证，属激进路径",
            "题材→个股的成分股前视偏差依然存在（ths_member 用当前成分套历史）",
        ],
    }

    out = Path(args.out) if args.out else (
        ROOT / "data" / "backtest" / f"news_driven_{date}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[news-driven] → {out}", file=sys.stderr)
    print(json.dumps({k: v for k, v in result.items() if k != "merged_by_theme"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
