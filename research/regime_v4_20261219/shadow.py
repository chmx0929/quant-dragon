"""只读纸面复核。独立检查涨停降温与高板减仓的整数口径，不生成委托或线上凭据。

输入应先由调用者核实交易日历与逐日资料来源。只接收截至同一信号日的连续 61 个交易日。
缺历史不能由本模块补造。调用者仍须独立执行 v4 的可买资格、风险核验与空仓约束。
"""

from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class State:
    day: int
    cooling: bool
    high: bool


def regime(day: int, sessions, limits) -> State:
    """sessions 为升序交易日 YYYYMMDD。limits 是同序的 (日期、涨停家数、最高连板数)。"""
    dates = tuple(sessions)
    rows = tuple(limits)
    if type(day) is not int or len(rows) != 61 or len(dates) != 61 or dates[-1] != day:
        raise ValueError("信号日或 61 日交易日历不完整")
    if any(type(t) is not int for t in dates) or any(
        x >= y for x, y in zip(dates, dates[1:])
    ):
        raise ValueError("交易日序列错误")
    for key, (t, hits, height) in zip(dates, rows, strict=True):
        if type(t) is not int or key != t or len(str(t)) != 8:
            raise ValueError("交易日未逐日匹配")
        datetime.strptime(str(t), "%Y%m%d")
        if type(hits) is not int or type(height) is not int or min(hits, height) < 0:
            raise ValueError("家数或连板数错误")
        if (hits == 0) != (height == 0):
            raise ValueError("最高板与当日涨停家数矛盾")
    previous = sum(r[1] for r in rows[:-1])
    current = sum(r[1] for r in rows[-20:])
    if previous <= 0:
        raise ValueError("过去 60 日涨停家数分母无效")
    return State(day, 60 * current < 19 * previous, sum(r[2] for r in rows[-5:]) >= 60)


def decision(state: State, branch: int, normal_bp: int, *, use_height=True):
    """收盘时只产出研究用的限价偏移、预算基点。normal_bp 来自独立影子账自身的已平仓记录。"""
    if not isinstance(state, State) or not all(
        type(v) is bool for v in (state.cooling, state.high, use_height)
    ):
        raise ValueError("市场状态缺失")
    if type(branch) is not int or branch not in (2903, 1277):
        raise ValueError("非原策略分支")
    if type(normal_bp) is not int or normal_bp not in (2500, 5000):
        raise ValueError("只接受 v4 原档预算")
    return (-50 if branch == 2903 else 0) - (50 if state.cooling else 0), normal_bp // (
        2 if use_height and state.high else 1
    )


def bid_fen(reference: int, lower: int, upper: int, cap: int):
    """次晨参考价和上下限必须已知。无有效价格返回 None。不能输入开盘价、日内极值。"""
    if any(type(v) is not int for v in (reference, lower, upper, cap)):
        raise ValueError("参考价和涨跌停须为整数分")
    if cap not in (-100, -50, 0) or not 0 < lower < reference < upper < 9999900:
        return None
    bid = min((reference * (10000 + cap) - 1) // 10000, upper - 1)
    return bid if bid >= lower else None
