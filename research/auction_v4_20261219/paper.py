"""离线影子规则的纯 Python 参考实现。无网络、无文件读写、无交易接口。

收盘时先核算今天已发生的事实，再更新观测和明天计划。当日量价只用来结算
早已确定的委托。观察组采用对称的开盘价假定，完全独立于真实和模拟账户。
"""

from __future__ import annotations
from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field
from fractions import Fraction
import math
from statistics import fmean
from typing import Hashable

EPS = 1e-11
ATR_DAYS = 14
MATURITY = 12
HISTORY = 20


@dataclass(frozen=True)
class Bar:
    ref: int
    opening: int
    high: int
    low: int
    close: int
    ceiling: int
    floor: int
    factor: float
    mark: float
    allowed: bool
    sale: bool
    valid: bool
    proof: bool = False

    @property
    def tradable(self):
        return (
            0 < self.floor < self.ref < self.ceiling < 9999900
            and self.floor <= self.opening <= self.ceiling
            and self.low > 0
            and self.high >= self.low
            and math.isfinite(self.factor)
            and self.factor > 0
        )


def atr(records):
    """输入最近 14 个连续交易日的 (参考价,开,高,低,收)，单位分。缺少有效行情时该倍率中性。"""
    if len(records) != ATR_DAYS:
        return None
    values = []
    for ref, op, hi, lo, close in records:
        if not (ref > 0 and op > 0 and hi >= lo > 0 and close > 0):
            return None
        values.append(100 * (max(hi, ref) - min(lo, ref)) / ref)
    return fmean(values)


def mild(last_three):
    """三天的下跌比例等权，先在每日有效截面数出严格跌超 5% 的家数。"""
    if len(last_three) != 3:
        return False
    if any(not (0 <= lost <= total and total > 0) for lost, total in last_three):
        raise ValueError("主板样本无效")
    return sum(Fraction(int(x), int(y)) for x, y in last_three) < Fraction(6, 100)


def buy_limit(leader, ref, lower, upper):
    if not 0 < lower < ref < upper < 9999900:
        return None
    amount = min(upper - 1, (ref * (9950 if leader else 10000) - 1) // 10000)
    return amount if amount >= lower else None


def sell_limit(raise_price, attempt, ref, lower, upper):
    """attempt 从 1 起按计划交易日计数，遇停牌照常计时，前两天使用当日参考价。"""
    if attempt < 1:
        raise ValueError("缺少待卖序号")
    if not 0 < lower < ref < upper < 9999900:
        return None
    if not raise_price or attempt > 2:
        return lower
    return max(lower, min(upper - 1, (ref * 10025 + 9999) // 10000))


def multiplier(activity, enabled):
    if not enabled or activity is None or not math.isfinite(activity):
        return 1.0
    z = min(1.5, max(0.5, activity / 4))
    return 0.5 * (1.0 + z)


def budget_bp(stock_history, activity, enabled, reserve=False):
    """返回总净值的万分数。空序列必须确实来自新账户，不能把丢失的记录传成空序列。"""
    if stock_history is None or any(
        not math.isfinite(r) or r <= -1 for r in stock_history
    ):
        raise ValueError("必须提供完整可核对的原分支平仓历史")
    base = 2500
    cut = (
        len(stock_history) >= 12
        and math.prod(1 + r for r in tuple(stock_history)[-12:]) < 1 - EPS
    )
    unit = round(base * multiplier(activity, enabled) * (0.95 if reserve else 1.0))
    bp = unit if cut else 2 * unit
    if not 0 < bp <= 6250:
        raise ValueError("预算越界")
    return bp


def entry(leader, b: Bar, observation=False):
    if not b.allowed or not b.tradable:
        return None
    limit = buy_limit(leader, b.ref, b.floor, b.ceiling)
    if limit is None or b.low >= limit:
        return None
    price = min(limit, b.opening if b.proof or observation else b.high)
    return limit, price


def exit_price(b: Bar, ask, observation=False):
    if ask is None or b.high <= ask or not b.tradable:
        return None
    if not b.sale and not (b.valid and b.opening == b.floor):
        return None
    return max(ask, b.opening if observation or b.proof else b.low)


def trigger(leader, age, mark, peak):
    if age >= (6 if leader else 4):
        return "mature"
    if not leader and mark <= peak * (0.97 + EPS):
        return "trail"
    return ""


@dataclass
class ShadowStock:
    """观察一笔 1 元预算的 v4 机会。到期未卖出的部分只在观察结果中盯市。"""

    symbol: Hashable
    leader: bool
    high: bool
    quantity: float = 0.0
    spent: float = 0.0
    peak: float = 0.0
    done: bool = False
    due: bool = False
    value: float = 0.0

    def settle(self, age, b: Bar):
        if self.done:
            return
        if age == 1:
            fill = entry(self.leader, b, observation=True)
            if fill is None:
                self.done = True
                return
            limit, price = fill
            self.spent = price / limit
            self.peak = price * b.factor / 100
            self.quantity = self.spent / self.peak
        elif self.due:
            price = exit_price(b, b.floor, observation=True)
            if price is not None:
                self.value = self.quantity * price * b.factor / 100 - self.spent
                self.done = True
                return
        if not b.mark > 0 or not math.isfinite(b.mark):
            raise ValueError("观察证券没有有效盯市")
        self.value = self.quantity * b.mark - self.spent
        self.peak = max(self.peak, b.mark)
        self.due = self.due or bool(trigger(self.leader, age, b.mark, self.peak))


@dataclass
class Group:
    day: int
    stocks: list[ShadowStock]
    eligible: int
    age: int = 0

    def settle(self, quotes):
        self.age += 1
        if self.age > MATURITY:
            raise ValueError("观察批次已结束")
        for stock in self.stocks:
            if not stock.done:
                stock.settle(self.age, quotes(stock.symbol))
        if self.age == MATURITY:
            top = fmean(x.value for x in self.stocks if x.high)
            low = fmean(x.value for x in self.stocks if not x.high)
            return top - low
        return None


def tail_group(day, leader, unselected):
    """排除原首名，要求原分支、市场门、技术条件、领涨 5% 门和风险资格。"""
    members = [
        (code, v) for code, v in unselected if v is not None and math.isfinite(v)
    ]
    if len(members) < 6:
        return None
    if len(set(code for code, v in members)) != len(members):
        raise ValueError("同一批次重复证券")
    ordered = sorted(v for code, v in members)

    # 线性分位数的两端各约三分之一，保留边界的并列值。
    def cut(k):
        i, r = divmod((len(ordered) - 1) * k, 3)
        if not r or ordered[i + 1] == ordered[i]:
            return ordered[i]
        return ordered[i] + r * (ordered[i + 1] - ordered[i]) / 3

    lo, hi = cut(1), cut(2)
    if lo >= hi:
        return None
    kept = [
        ShadowStock(code, leader, v >= hi) for code, v in members if v <= lo or v >= hi
    ]
    return Group(day, kept, len(members))


@dataclass
class Feedback:
    """仅接收按交易日连续投递的完整观察。缺少前序时失败，不自动清空。"""

    prior: int = 0
    batches: list[Group] = field(default_factory=list)
    scores: deque = field(default_factory=lambda: deque(maxlen=HISTORY))

    @property
    def enabled(self):
        return len(self.scores) == HISTORY and fmean(self.scores) > 0.0

    def close(self, day, prior, quotes, new_group=None):
        if self.prior != prior or day <= prior:
            raise ValueError("交易日链不连续")
        if new_group is not None and (new_group.day != day or new_group.age):
            raise ValueError("当天新批次的日期或计时不符")
        # 先处理工作副本，后续某只股票缺行情时不能让前面几批偷偷多走一天。
        outstanding = []
        released = []
        scores = self.scores.copy()
        for g in deepcopy(self.batches):
            value = g.settle(quotes)
            if value is None:
                outstanding.append(g)
            else:
                released.append((g.day, value, g.eligible))
                scores.append(value)
        if new_group:
            outstanding.append(deepcopy(new_group))
        self.scores = scores
        self.batches = outstanding
        self.prior = day
        return released
