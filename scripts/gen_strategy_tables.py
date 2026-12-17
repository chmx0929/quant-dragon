#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 A21337「各层买卖点」表格（README / A21337_STRATEGY 共用），并校验参数一致。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import a21337 as c  # noqa: E402

NL = chr(10)
BEGIN = "<!-- LAYERS:BEGIN（由 scripts/gen_strategy_tables.py 生成，勿手改） -->"
END = "<!-- LAYERS:END -->"
TARGETS = [ROOT / "README.md", ROOT / "docs" / "A21337_STRATEGY.md"]


def _rows():
    a, b = c.LEADER, c.BREAKOUT
    if a.cap != -50 or b.cap != 0 or c.OFFER != (0, 0, 0, 0):
        raise ValueError("限价或退出规则变更后需要先更新摘要生成器")
    return [
        (
            "基础池",
            f"沪深主板，上市满 {c.LISTED_MIN_DAYS} 个交易日，非 ST、非退市整理。排除在查、历史调查待核及未来 {c.UNLOCK_DAYS} 个自然日解禁风险。",
            "持仓按原卖点处理。",
        ),
        (
            "分支",
            f"主板站上前 20 日均线占比 ≥{c.BREADTH_SPLIT:.0%} 走{a.name}，否则走{b.name}。本侧市场门未通过时不新买。",
            "切换只影响新信号。",
        ),
        (
            "同群",
            f"用 T−1 截止的 40 日去市场收益建群。至少两名有效同伴，当日平均涨幅为正且上涨比例 ≥50%。{c.CONCEPTS} 个业务概念、业务 ETF 和期货分别命名。",
            "名称不影响退出。",
        ),
        (
            a.name,
            f"情绪 ≥{c.SENTIMENT_MIN} 且涨停 ≥{c.LIMIT_UP_MIN} 家。平均相关 ≥0.50，群近 3 日均涨幅为正。个股涨幅 >{a.min_gain:g}%，收盘位置 >{a.min_location:.0%}。首名相对前五日均价涨幅 ≥{c.MOMENTUM_MIN:g}%，次晨按{c.price_text(a.cap)}申报。",
            f"持有满 {a.hold} 个交易日发出退出信号。",
        ),
        (
            b.name,
            f"主板成交额比 >{c.AMOUNT_RATIO:g} 且上涨占比 >{c.ADVANCE_MIN:.0%}。个股涨幅 >{b.min_gain:g}%，收盘位置 >{b.min_location:.0%}，突破前 10 日最高价。次晨按{c.price_text(b.cap)}申报。",
            f"满 {b.hold} 个交易日或收盘自高点回撤 ≥{b.trail}%，先到者触发。",
        ),
        (
            "执行",
            f"收盘空仓才取第一名。本分支满 {c.WINDOW} 笔且最近 {c.WINDOW} 笔个股复合收益为负，预留 {c.REDUCED_BP / 10000:.0%}，其余 {c.BUDGET_BP / 10000:.0%}。全天限价，不递补。",
            "含买入日计时，最早下一交易日挂当日跌停价。停牌、封死跌停或缺有效晨核则延卖。",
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
