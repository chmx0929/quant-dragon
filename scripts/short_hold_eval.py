# -*- coding: utf-8 -*-
"""兼容入口：短打评估唯一实现已迁到 `scripts/short_optimize.py`。

2026-11-07 起不再维护第二套收益口径。旧实现的问题：
- 剔除单候选日；
- 用 T+1 全天成交额筛选/排序（前视）；
- 固定 0.16% 成本，低于真实费率；
- 把重叠持仓收益直接复利，夸大累计收益。

请使用：
  python scripts/short_optimize.py --start 20240102 --per-theme 1
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    from scripts.short_optimize import main as impl
    return impl()


if __name__ == "__main__":
    sys.exit(main())
