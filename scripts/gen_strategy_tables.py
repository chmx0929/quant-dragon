#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 A21337「各层买卖点」表格（README / A21337_STRATEGY 共用），并校验参数一致。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import a21337_gh45 as cfg  # noqa: E402

NL = chr(10)
BEGIN = "<!-- LAYERS:BEGIN（由 scripts/gen_strategy_tables.py 生成，勿手改） -->"
END = "<!-- LAYERS:END -->"
TARGETS = [ROOT / "README.md", ROOT / "docs" / "A21337_STRATEGY.md"]


def _rows():
    c = cfg.base
    a, b = c.LEADER, c.BREAKOUT
    fast, slow = (cfg.TERMS[w] for w in cfg.SIDES)
    fa, fb = fast[a.buy], fast[b.buy]
    sa, sb = slow[a.buy], slow[b.buy]
    if (fa.style, fb.style, sa.style, sb.style) != (
        "G",
        "H",
        "split",
        "fixed",
    ) or fa.discount != sa.discount:
        raise ValueError("分侧规则已变，请同步更新摘要")
    return [
        (
            "基础池",
            f"沪深主板，上市满 {c.LISTED_MIN_DAYS} 个交易日，非 ST、非退市整理。排除在查、待核及解禁风险，查至下一交易日后 {c.UNLOCK_DAYS} 个自然日。",
            "原仓按买入时锁定的分支管理。",
        ),
        (
            "同群",
            f"按截至 T−1 的 40 日去市场收益建群。T 日至少两名有效同伴，平均涨幅为正且上涨比例 ≥50%。{c.CONCEPTS} 个业务概念、业务 ETF 与期货分别命名。",
            "名称不改变卖点。",
        ),
        (
            "分支与首名",
            f"站上前 20 日均线比例 ≥{c.BREADTH_SPLIT:.0%} 走领涨，否则走突破。每晚只取首名，不递补。K 风险命中时两侧都暂停新增。",
            "不主动换股。已触发的卖单不能撤销。",
        ),
        (
            a.name,
            f"涨停 ≥{c.LIMIT_UP_MIN} 且原或成熟情绪 ≥{c.SENTIMENT_MIN} 才排序。首名较前五日均价上涨 ≥{c.MOMENTUM_MIN:g}%。开仓须成熟情绪过门。两侧均折让 {fa.discount} 基点。",
            f"快侧第 {fa.span} 日判定续持。慢侧 {cfg.FIRST_PART}% 与 {100 - cfg.FIRST_PART}% 分别从第 {cfg.FIRST_AGE}、{cfg.SECOND_AGE} 日检查，第 {sa.span} 日触发余量。",
        ),
        (
            b.name,
            f"主板成交额比 >{c.AMOUNT_RATIO:.2f} 且上涨占比 >{c.ADVANCE_MIN:.0%}。快侧折让 {fb.discount} 基点，慢侧折让 {sb.discount} 基点。",
            f"两侧收盘回落 ≥{cfg.TRAIL}% 优先退出。快侧第 {fb.span} 日起逐晚复核，最多再留 {fb.extra} 晚。慢侧第 {sb.span} 日到期。",
        ),
        (
            "资金",
            f"全空且有新单才重分本金。快侧 {cfg.WEIGHT_HIGH}% 或 {cfg.WEIGHT_LOW}%，慢侧取余。每侧按本分支近 {cfg.WINDOW} 笔完全平仓结果和波幅、成交额等定额，上限为本侧 {cfg.MAX_BP / 10000:.1%}。",
            "分侧核算现金与余量，同信号卖清后合计一笔。不得预支当日卖款。",
        ),
        (
            "执行",
            "次晨严格低于折后参考价，按整分定价。可申报晨核须 09:23 前完成飞书回读和本地确认。未成买单当日失效。",
            f"买入日计第 1 日，最早次一交易日卖。符合提价条件时前 {cfg.LIFT_DAYS} 个应卖日快慢侧分别上浮 {fa.lift}、{sa.lift} 基点，其他挂跌停。未穿价或停牌延卖。",
        ),
    ]


def _block() -> str:
    lines = [
        "## 买卖点速查",
        "",
        "> 下表为配置摘要。精确筛选、排序和成交规则见策略正文。",
        "",
        "| 层级 | 买点 | 卖点 |",
        "|---|---|---|",
    ]
    for layer, buy, sell in _rows():
        lines.append(f"| **{layer}** | {buy} | {sell} |")
    return NL.join(lines) + NL


def _replace(path: Path, block: str) -> bool:
    t = path.read_text(encoding="utf-8")
    if BEGIN in t and END in t:
        i, j = t.index(BEGIN), t.index(END) + len(END)
        new = t[:i] + BEGIN + NL + block + NL + END + t[j:]
    else:
        raise ValueError(f"{path.name} 缺少策略表标记")
    if new != t:
        path.write_text(new, encoding="utf-8", newline="\n")
        return True
    return False


def main() -> int:
    write = "--write" in sys.argv
    block = _block()
    changed = []
    for p in TARGETS:
        t = p.read_text(encoding="utf-8")
        if write:
            if _replace(p, block):
                changed.append(p.name)
        else:
            if BEGIN not in t or END not in t:
                print(f"[FAIL] {p.name} 缺 LAYERS marker")
                return 2
            i, j = t.index(BEGIN), t.index(END)
            if t[i:j] != BEGIN + NL + block + NL:
                print(f"[FAIL] {p.name} 层表与 config 不一致（请跑 --write）")
                return 2
    if write:
        print("[layers] 已更新：", ", ".join(changed) or "无变化")
    else:
        print("[layers] 一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
