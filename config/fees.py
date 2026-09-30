# -*- coding: utf-8 -*-
"""真实费率模型（用户实际券商费率，2026-09-30）

- 佣金：万分之 0.854（0.00854%），**买卖双向**，**最低 5 元/笔**
- 佣金已含交易所规费；**深市过户费**也已含在佣金里
- 沪市过户费 0.001%/边 —— 用户只提到"深圳股票的过户费"已包含，故沪市按**单列**处理
- 印花税 0.05%：卖出单边，这是税，任何券商都无法包含
- 滑点 0.15%/边：不是费用，是冲击成本假设，与费率无关，保留

★ 关键：**最低 5 元** 让费率变成非线性的。
   盈亏平衡的单笔金额 = 5 / 0.0000854 = **58,548 元**
   —— 单笔低于 5.86 万，实际费率就高于名义费率，越小越贵。
"""
from __future__ import annotations

COMMISSION_RATE = 0.0000854    # 万分之 0.854
COMMISSION_MIN = 5.0           # 最低 5 元/笔（买卖各收一次）
STAMP_TAX = 0.0005             # 印花税 0.05%，卖出单边
TRANSFER_FEE_SH = 0.00001      # 沪市过户费 0.001%/边（深市已含在佣金内）
SLIPPAGE = 0.0015              # 滑点 + 冲击成本（单边）

BREAK_EVEN_NOTIONAL = COMMISSION_MIN / COMMISSION_RATE   # 58,548 元


def commission(amount: float) -> float:
    """单边佣金（含规费/深市过户费），带最低 5 元。"""
    return max(amount * COMMISSION_RATE, COMMISSION_MIN)


def transfer_fee(amount: float, code: str) -> float:
    """沪市过户费；深市为 0（已含在佣金里）。"""
    return amount * TRANSFER_FEE_SH if str(code).endswith(".SH") else 0.0


def buy_cash(amount: float, code: str) -> float:
    """买入实际占用的现金 = 成交额 + 费用 + 滑点。"""
    return amount + commission(amount) + transfer_fee(amount, code) + amount * SLIPPAGE


def sell_cash(amount: float, code: str) -> float:
    """卖出实际到手现金 = 成交额 - 费用 - 印花税 - 滑点。"""
    return (amount - commission(amount) - transfer_fee(amount, code)
            - amount * STAMP_TAX - amount * SLIPPAGE)


def round_trip_pct(notional: float, code: str = "600000.SH") -> float:
    """给定单笔金额的往返总成本（%），用于快速估算。"""
    if notional <= 0:
        return 0.0
    c = buy_cash(notional, code)
    p = sell_cash(notional, code)
    return (c - p) / notional * 100
