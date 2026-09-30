#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""确定性抽样 —— 全项目唯一实现。

★ 为什么单独抽出来
------------------
这段逻辑原先在 `scripts/backtest_ab_v2.py` / `scripts/backtest_ab_tx.py` 各写一份，
2026-09-30 又需要第三份（线上 `scripts/low_absorb.py` 改用抽样取票）。
三份实现一定会漂移，而漂移的后果是**线上口径 ≠ 回测口径** ——
正是审计陷阱 136 描述的那类问题（两边都对，只是不是同一个东西）。

★ 为什么必须「按 sha1 稳定排序」而不是 `list(set)[:k]`
----------------------------------------------------
Python 的字符串哈希每进程随机化（`PYTHONHASHSEED`），同一个 `set` 在不同运行里
迭代顺序不同 ⇒ 每次抽到的子样本都不一样，**回测结论不可复现**。
sha1 排序同时满足两点：可复现 + **不偏向 ts_code 前缀**
（前缀 ≈ 交易所：`600xxx` 沪主板 / `000xxx` 深主板，按代码序取前 k 会系统性偏向沪市）。

★ 为什么要用抽样而不是「按分数排序取 Top」
------------------------------------------
2026-09-30 组合层回测实测（见 `reports/portfolio-20260930.html`）：
按打分排序取 Top-N 的**选股增量在 3 个候选源 × 3 个 N 上全部为负，且随集中度单调恶化**
（B0 Top5 −0.984pp / Top10 −0.977pp / Top20 −0.732pp）。
原因是打分由「放量倍数 / 涨幅位置 / 成交额 / 换手 / 距 MA20」构成，
**全是"已发生过的强势"的度量，在 5 日尺度上是反转信号**。

而 `scripts/backtest_ab_tx.py` 里被验证有效的 **B2 组用的就是本函数**
（`for c in _stable_sample(cand2, per_theme_cap)`），B2T 才是打分排序。
⇒ 线上改用本函数取票，等于把线上口径对齐到**已被验证的那个口径**。
"""
from __future__ import annotations

import hashlib


def stable_sample(pop, k: int) -> list[str]:
    """从 `pop` 中确定性抽取 k 个元素（返回升序）。

    性质：
      - **可复现**：与 `PYTHONHASHSEED` 无关，同输入永远同输出；
      - **无前缀偏差**：不偏向 ts_code 前缀（≈ 交易所）；
      - **无信息**：不使用任何行情/评分输入 —— 这是刻意的，见模块 docstring。

    `len(pop) <= k` 时返回全量（升序），不重复抽取。
    """
    items = list(pop)
    if len(items) <= k:
        return sorted(items)
    items.sort(key=lambda c: hashlib.sha1(str(c).encode("utf-8")).hexdigest())
    return sorted(items[:k])
