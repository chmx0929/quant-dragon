# -*- coding: utf-8 -*-
"""factors —— 因子构建与有效性评估的**单一源**。

为什么单独成包
--------------
2026-11-12 之前的实际状态：

- 因子公式写在 `scripts/excess_model.py::_build_rows` 一个 190 行的循环里，
  外部（`factor_ic.py` / `factor_ablation.py`）只能读**已经算好的行**，
  无法单独复算某个因子，也无法对公式做单元测试；
- 因子集合是四份手写列表（`FEATURES_PROD/EXT/V2/SEL`），
  分组又是一份手写字典（`FACTOR_GROUPS`）。两边靠人肉同步，
  结果 `net_inflow_5d` 进了 `FEATURES_V2` 却没进任何分组，
  消融脚本却仍把 37 维标成「all36」；
- 因子有效性只看日度 IC 均值，没有覆盖度、显著性、分位价差与单调性，
  一个只在 20% 样本上有效的因子和一个全样本有效的因子无法区分。

现在拆成四块，边界固定：

| 模块 | 职责 | 约束 |
|:--|:--|:--|
| `spec.py` | 因子元数据 + 集合定义 + 一致性审计 | 只描述，不计算 |
| `price.py` | 个股量价因子的纯函数 | 输入数组/下标 → 数值，无 I/O |
| `context.py` | 市场宽度、行业中性、行业动量 | 只读当日横截面，不用未来数据 |
| `evaluate.py` | IC / ICIR / NW-t / 分位价差 / FDR | 只吃「因子值 + 标签」，不训练模型 |

**新增因子的唯一路径**：在 `spec.py` 注册 → 在对应计算模块实现 →
在 `FEATURES_*` 里按需引用 → `audit()` 与测试自动校验，不再手改分组字典。
"""
from __future__ import annotations

from .spec import (CANDIDATE_GROUPS, FACTOR_GROUPS, FEATURES_ALPHA,
                   FEATURES_CANDIDATES, FEATURES_EXT, FEATURES_FLOW, FEATURES_FULL,
                   FEATURES_PROD, FEATURES_RESEARCH, FEATURES_SEL, FEATURES_V2,
                   FEATURES_SEL3, FEATURES_WATCH, audit, ensure_consistent,
                   spec_of)

__all__ = [
    "CANDIDATE_GROUPS", "FACTOR_GROUPS", "FEATURES_CANDIDATES", "FEATURES_EXT",
    "FEATURES_FLOW", "FEATURES_FULL", "FEATURES_PROD", "FEATURES_RESEARCH", "FEATURES_SEL",
    "FEATURES_SEL3",
    "FEATURES_V2", "FEATURES_WATCH", "FEATURES_ALPHA", "audit",
    "ensure_consistent", "spec_of",
]
