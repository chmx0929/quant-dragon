# -*- coding: utf-8 -*-
"""板块口径层（2026-11-12 新增）。

## 这个包是什么

国金证券的板块体系是**申万行业（一级 HZ / 二级 HY）+ 概念 GN**，
与项目原有的**同花顺概念**体系不是同一套口径。本包只承载"两套口径怎么对上"
这件事，**不改任何策略常量、不改选股链路**。

对外只有一个模块：

| 模块 | 职责 | 是否接主链路 |
|---|---|---|
| `guojin_blocks` | 国金板块代码 ↔ 名称 ↔ 同花顺行业代码；名称级交叉对照 | ❌ 只读信息层 |

## 为什么不接主链路（理由必须写清，否则三个月后没人知道）

1. **覆盖不够**：国金随包白名单 162 条**全是申万行业**，不含概念板块；
   项目题材池以概念为主，名称级能对上的只是少数（真实覆盖率见
   `guojin_blocks.cross_check_themes()` 的实跑结果，不在本注释里写死数字）。
2. **口径不同源**：把"题材"换成"行业"会改变候选宇宙与排序键，
   属于策略侧口径改动，须先回测取证（README 纪律 17/18）。
3. **静态清单不是 PIT**：白名单是清单快照，不含成分股 `in/out_date`，
   接进来也补不了前视偏差（README「前视偏差：无法修」）。

⇒ 定位与 `quant.ths_concept.registry`（一票多标签）一致：
**纯新增信息层，供报告/诊断/交叉校验使用**。哪天真要接主链路，
按纪律先出回测证据，不要以"数据更全"为理由直接换。
"""
from quant.sector.guojin_blocks import (  # noqa: F401
    DEFAULT_SNAPSHOT, DEFAULT_VINTAGE, LEVEL_BY_PREFIX,
    Block, BlockHit, block_coverage, by_code, clear_cache, cross_check_themes,
    from_ths, load_blocks, resolve_block, snapshot_meta, to_ths,
)

__all__ = [
    "DEFAULT_SNAPSHOT", "DEFAULT_VINTAGE", "LEVEL_BY_PREFIX",
    "Block", "BlockHit", "load_blocks", "clear_cache", "snapshot_meta",
    "by_code", "to_ths", "from_ths", "resolve_block",
    "cross_check_themes", "block_coverage",
]
