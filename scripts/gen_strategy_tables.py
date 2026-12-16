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
BEGIN = '<!-- LAYERS:BEGIN（由 scripts/gen_strategy_tables.py 生成，勿手改） -->'
END = '<!-- LAYERS:END -->'
TARGETS = [ROOT / 'README.md', ROOT / 'docs' / 'A21337_STRATEGY.md']


def _rows():
    return [
        ("选股池", "沪深主板、上市满 60 日、非 ST/退；排除证监会未结案、未来 30 日解禁。", "风险排除只约束新增，不触发持仓卖出。"),
        ("大盘（市场）", f"情绪分 ≥{c.SENTIMENT_MIN} 且涨停股数 ≥{c.LIMIT_UP_MIN}；上涨家数占比 ≥{c.BREADTH_SPLIT:.0%} 走超跌修复，否则放量启动。", "不单独清仓；已有待卖继续。"),
        ("概念与同伴", f"{c.CONCEPTS} 个业务概念；指数趋势、业务证据、强同群/指数联动、价格群同伴；按强同群→本人财报→有财报同伴数排序。", "买入后锁定概念与分支，不随新信号切换。"),
        ("个股 · 超跌修复", f"昨收相对第 {','.join(map(str,c.REBOUND_LOOKBACKS))} 日至少 {c.REBOUND_MIN_DROPS} 个跌幅 >{c.REBOUND_DROP_PCT}%；当日涨幅 >0、收盘 ≥ 开盘、收盘位置 >{c.REBOUND_CLOSE_POS_MIN:.0%}；成交额 ≥{c.REBOUND_AMOUNT_MIN} 亿；市值 ≤{c.REBOUND_MV_MAX:.0f} 亿；股价 >{c.REBOUND_PRICE_MIN} 元；价格群未弱；概念 5 日 ≥{c.REBOUND_CONCEPT_5D_MIN}% 且站上 {c.REBOUND_CONCEPT_MA} 日线；过修复分支同伴财报条件。", f"持有满 {c.REBOUND_HOLD_DAYS} 日；或概念破 {c.REBOUND_EXIT_CONCEPT_MA} 日线且 3 日 <{c.REBOUND_EXIT_CONCEPT_3D}%。"),
        ("个股 · 放量启动", f"{c.VOLUME_GAIN_MIN}% < 涨幅 < {c.VOLUME_GAIN_MAX}%；成交额 ≥{c.VOLUME_AMOUNT_MIN} 亿且 >前 10 日均额 ×{c.VOLUME_AMOUNT_RATIO}；收盘 >前 {c.VOLUME_CLOSE_MA} 日均价；昨收相对前 {c.VOLUME_CLOSE_MA} 日均价涨幅 <{c.VOLUME_PRECLOSE_DEV}%；股价 ≥{c.VOLUME_PRICE_MIN} 元；同群同伴平均上涨且 ≥{c.VOLUME_PEER_UP_RATIO:.0%} 上涨。", f"持有满 {c.VOLUME_HOLD_DAYS} 日；或 +{c.VOLUME_TAKE_PROFIT}% 止盈 / {c.VOLUME_STOP_LOSS}% 止损。"),
        ("执行", f"单仓、全额复投；修复开盘放弃线 +{c.REBOUND_ENTRY_CAP}%；启动严格低于参考价（0% 上浮，平开不买）；达到即放弃、不递补；不连接券商下单。", "开盘跌停/停牌不能卖则保留待卖；买入日可发卖信号，最早下个交易日开盘卖。"),
    ]


def _block() -> str:
    lines = [
        "## 二、各层买卖点一览（大盘 / 概念 / 个股）",
        "",
        "> 本表由 scripts/gen_strategy_tables.py 生成，读取 config/a21337.py。修改参数后跑 python scripts/gen_strategy_tables.py --write 重生成。",
        "",
        "| 层级 | 买点 | 卖点 |",
        "|---|---|---|",
    ]
    for layer, buy, sell in _rows():
        lines.append(f"| **{layer}** | {buy} | {sell} |")
    return NL.join(lines) + NL


def _replace(path: Path, block: str) -> bool:
    t = path.read_text(encoding='utf-8')
    if BEGIN in t and END in t:
        i, j = t.index(BEGIN), t.index(END) + len(END)
        new = t[:i] + BEGIN + NL + block + NL + END + t[j:]
    else:
        anchor = '## 一、A21337 是什么' if path.name == 'README.md' else None
        if anchor and anchor in t:
            k = t.index(anchor)
            new = t[:k] + BEGIN + NL + block + NL + END + NL + NL + t[k:]
        else:
            new = t + NL + BEGIN + NL + block + NL + END + NL
    if new != t:
        path.write_text(new, encoding='utf-8')
        return True
    return False


def main() -> int:
    write = '--write' in sys.argv
    block = _block()
    changed = []
    for p in TARGETS:
        t = p.read_text(encoding='utf-8')
        if write:
            if _replace(p, block):
                changed.append(p.name)
        else:
            if BEGIN not in t or END not in t:
                print(f'[FAIL] {p.name} 缺 LAYERS marker')
                return 2
            i, j = t.index(BEGIN), t.index(END)
            if t[i:j] != BEGIN + NL + block + NL:
                print(f'[FAIL] {p.name} 层表与 config 不一致（请跑 --write）')
                return 2
    if write:
        print('[layers] 已更新：', ', '.join(changed) or '无变化')
    else:
        print('[layers] 一致')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
