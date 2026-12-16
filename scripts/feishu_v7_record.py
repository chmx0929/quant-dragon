#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 P01 角色策略说明。写入统一由 online.p01.roles_sheet 管理。"""
from __future__ import annotations
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.v7_feishu_rows import rows as _feishu_rows  # noqa: E402


def strategy_rows() -> list:
    """策略说明（合并策略分层后）：通用口径 + 各层买卖点 + 执行风控。"""
    from engine import v7_layers
    rows = [list(r) for r in _feishu_rows() if r]
    rows.append([])
    rows.append(["各层买卖点（config/roles_online.py 和 config/v7.py）"])
    rows.append(["层级", "买点", "卖点", "买点依据", "卖点依据"])
    for r in v7_layers._layers():
        rows.append([r["layer"], r["buy"], r["sell"], r["buy_why"], r["sell_why"]])
    rows.append([])
    rows.append(["执行与风控（跨层）", "规则", "依据"])
    for e in v7_layers.execution_rows():
        rows.append([e["item"], e["rule"], e["why"]])
    return rows


def main() -> int:
    print("旧写表入口已停用。P01 已归档（2026-12-16）；历史回放核验见 python -m online.p01.roles_sheet verify。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
