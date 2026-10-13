# -*- coding: utf-8 -*-
"""同花顺概念体系适配层（2026-10-13 新增）。

## 模块边界（重要）

本包是**只读信息层 + 匹配修复层**，分两部分：

1. **匹配修复（`resolve` / `catalog`）** —— 修掉「用海外指数判断 A 股板块阶段」这个
   实测 bug（原 `quant/limit_up/ths_index.find_ths_index` 不过滤交易所）。
   这部分**会被 `stage.classify` 使用**，属于「修 bug」，
   但它会改变阶段判定结果 ⇒ 须重跑派生并报告口径变化（纪律 8 / 9）。

2. **一票多标签（`registry`）** —— **纯新增信息层**，不接入选股/阶段链路。
   把「题材归属」从「单标签」升级为「多标签」属于**策略侧口径改动**，
   须先回测证明正增量（纪律 17 / 18）。⚠️ **注意**：纪律 29 已于 2026-10-13 取消
   策略冻结期 ⇒ 「不接主链路」的理由**不再是冻结期**，而是：
   ① 改路由键 / 候选宇宙须先取证；② 数据源 `ths_member` 无 PIT（纪律 16）。
   ★ 用户本轮指示的「一股多题材」落在 `kpl_list.theme` 侧
   （`engine/theme_pick.py::_ladder_themes` 展开复合名），**不经过 registry**。

3. **钉定解析（`resolve_pinned`）** —— 给「题材名 → 同花顺指数」提供**人工绑定 + 机器校验**
   的 fail-closed 路径，消除子串模糊匹配隐患（纪律 43）。由 `theme_map.THS_VERIFIED`
   驱动，线上 `theme_pick` 用它、离线回测不用（校验要联网 + 吃配额）。

## 为什么值得做（实测依据）

- `ths_index()` 2517 条：A 股 1666 / 美股 558 / 港股 293。
  原匹配不过滤 `exchange` ⇒ 「电气设备」命中 HK 指数 871011.TI（已停更于 2026-07-24）、
  「电子商务」命中 HK 指数 875122.TI（**A 股无任何同名指数**）。
- 一票多标签是常态：抽样 200 个概念，覆盖 5573 只 A 股，**平均 7.9 个标签、中位 7、最多 37**，
  只有 **2.3%** 的票只挂 1 个概念。
"""
from quant.ths_concept.catalog import (  # noqa: F401
    ALLOWED_TYPES, A_SHARE_SUFFIX, SEG_PRIORITY, TYPE_NOTE,
    Catalog, IndexRow, clear_cache as clear_catalog_cache, load_catalog,
)
from quant.ths_concept.registry import ConceptRegistry  # noqa: F401
from quant.ths_concept.resolve import (  # noqa: F401
    DEFAULT_MAX_AGE_DAYS, ResolveResult,
    clear_cache as clear_resolve_cache, resolve_pinned, resolve_theme,
)

__all__ = [
    "ALLOWED_TYPES", "A_SHARE_SUFFIX", "SEG_PRIORITY", "TYPE_NOTE",
    "Catalog", "IndexRow", "load_catalog", "clear_catalog_cache",
    "ConceptRegistry",
    "DEFAULT_MAX_AGE_DAYS", "ResolveResult", "resolve_theme", "resolve_pinned",
    "clear_resolve_cache",
]
