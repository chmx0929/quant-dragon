# -*- coding: utf-8 -*-
"""真实费率模型（用户实际券商费率，2026-09-30）

v7 同时报告毛收益及参考净收益。回测用 round_trip_pct(1_000_000, "600000.SH")
估算往返费用与双边滑点，并在逐笔及日净值中扣除。此为统一名义金额下的成本模型；
实际成交可按证券、金额、买卖方向逐边核算。费率和最低佣金用于台账与容量研究。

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

import math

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


def report_roundtrip_pct(report: dict) -> float | None:
    """读取回测实际往返成本（百分点）；兼容只保存四位小数的历史报告。"""
    exact = report.get("cost_all_in_pct_exact")
    if exact is not None:
        return float(exact)
    rounded = report.get("cost_all_in_pct")
    if rounded is None:
        return None
    configured = round_trip_pct(1_000_000, "600000.SH")
    return configured if round(configured, 4) == float(rounded) else float(rounded)


# ============================================================ 平方根市场冲击模型
# 为什么要单独建模
# ----------------
# 上面那套 buy_cash/sell_cash 里的 SLIPPAGE 是**固定 0.15%/边**，与"这笔单子有多大"
# 无关。这在两个方向上都会出错：
#   · 小账户（10 万）→ 高估成本。单笔 5 千元、参与率 0.003%，真实冲击不到 1bp，
#     固定 0.15% 相当于白扣 15bp/边。
#   · 大账户（1 亿）→ 低估成本。单笔 500 万、参与率 3%，真实冲击可达数十 bp，
#     固定 0.15% 反而成了乐观口径。
# ⇒ 用学界与业界共识的 **平方根冲击定律**（Almgren/Kyle 一族）替代：
#
#       单边冲击(bp) = 半价差(bp) + k × 日波动(bp) × sqrt(参与率)
#       参与率      = 单笔名义金额 / 日均成交额
#
# k 取 1.0（股票类资产的常用中值，文献区间 0.5~1.5）。
# ★ 本模型**默认不参与**既有回测（保历史数字可比），需显式调用。

IMPACT_K = 1.0          # 平方根定律系数
TICK = 0.01             # A 股最小变动价位（元）


def half_spread_bps(price: float) -> float:
    """半价差（bp）。A 股一个 tick = 0.01 元，双边跨一档 ⇒ 单边约半档。"""
    if price <= 0:
        return 5.0
    return (TICK / price) / 2.0 * 1e4


def impact_bps(price: float, notional: float, adv_yuan: float,
               sigma_daily_pct: float, k: float = IMPACT_K) -> float:
    """单边市场冲击（bp）。adv_yuan 为日均成交额（元）。"""
    if adv_yuan <= 0 or notional <= 0:
        return half_spread_bps(price)
    part = notional / adv_yuan
    return half_spread_bps(price) + k * (sigma_daily_pct * 100.0) * math.sqrt(part)


def round_trip_pct_impact(price: float, notional: float, adv_yuan: float,
                          sigma_daily_pct: float) -> float:
    """往返总成本（%）= 佣金×2 + 印花税 + 冲击×2 + 过户费。"""
    comm = commission(notional) / notional * 100.0 if notional > 0 else 0.0
    imp = impact_bps(price, notional, adv_yuan, sigma_daily_pct) / 100.0
    return comm * 2 + STAMP_TAX * 100.0 + imp * 2 + TRANSFER_FEE_SH * 100.0


def capacity_curve(sizes: list[float], price: float, adv_yuan: float,
                   sigma_daily_pct: float, n_pos: int,
                   gross_edge_pct: float, turns_per_year: float) -> list[dict]:
    """容量-成本曲线：不同账户规模下的单笔成本与年度净期望。

    gross_edge_pct : 单笔毛期望（%），取自回测的"净期望 + 固定成本"反推
    turns_per_year : 年换手次数（每笔一次往返）
    """
    out = []
    for s in sizes:
        notional = s / max(n_pos, 1)
        rt = round_trip_pct_impact(price, notional, adv_yuan, sigma_daily_pct)
        net = gross_edge_pct - rt
        out.append({
            "account": round(s / 1e4, 1),
            "notional": round(notional, 0),
            "participation_pct": round(notional / adv_yuan * 100, 4) if adv_yuan else 0.0,
            "impact_bps_side": round(impact_bps(price, notional, adv_yuan, sigma_daily_pct), 2),
            "round_trip_pct": round(rt, 3),
            "net_edge_pct": round(net, 3),
            "net_annual_pct": round(net * turns_per_year, 1),
        })
    return out
