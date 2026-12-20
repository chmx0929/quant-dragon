"""所有参数在信号收盘可冻结。仓位归属随仓位保存，新年度只替换新订单的设置。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

from research.exit_v4_20261220 import design as d


class Rule(NamedTuple):
    arm: int = 0  # 防守 K、防守 K15W、G、W、K15W、v4
    lead: int = 50  # 领涨、突破折价基点
    br: int = 20
    life: int = 5  # 领涨、突破通常的到期日
    life_b: int = 3
    trail: int = 2  # 突破百分数回撤线
    lift: int = 40
    wait: int = 2
    style: int = 5  # 0 固定，1 替换，2 独立减弱，3 延长，4 换与延，5 三项，6 比分，7 市况，8 现金对照，9 仅到期，10 全部机会，11–15 二级判断整笔或分份
    hold: int = 5  # 持仓分数
    quality: int = 5  # 首名分数
    market: int = 1  # 市况分数
    weak: int = -25  # 旧型为弱势线，11–15 型为第二道全卖门槛
    hurdle: int = 0  # 候选的最低质量
    edge: int = 15  # 换股的相对优势
    surround: int = -25
    strong: int = 25
    start: int = 2
    extra: int = 2
    share: int = 100  # 弱势或更好首名首次触发卖出原数量的 %，100 整笔
    parallel: int = 0  # 隔夜可用现金同步换入新首名，目标预算乘此百分比
    cap: int = (
        75  # 625 专指 62.5%。假定卖不掉的情况下，本侧仓位加新冻结款不得超过目标上限
    )
    both: int = 1  # 0 仅领涨动态，1 两分支，2 仅突破
    improve: int = 0  # 1 给提前退出平静提价，0 只给到期
    filter: int = 0  # 0 不额外过滤，1/2/3 按质量/市况/两者，4 弱时半仓，5–7 动态报价，8–12 延卖后接单
    bid_adj: int = 0  # 同步换入附加的折扣
    fallback: int = 0  # 0 时间上限，1 累计波动，2 三日转弱，3 上一轮慢侧分批
    guard: int = 0  # ATR 强制止损，百分之一倍
    unit: int = 100  # 预算额外倍率
    feasible: int = 0  # 1 仅预留足额，2 还要求另一侧没有常规单
    protect: int = 0  # 启动利润保护的波幅百分点，如 200 指 2 倍
    setback: int = 0  # 从收盘高点回落的波幅百分点，0 达标即触发
    liquidate: int = 0  # 1 完整退出，0 只处理第一份
    cool: int = 0  # 仅当市场分为负时触发保护

    def checked(self):
        assert 0 <= self.arm < len(d.ARMS) and self.style in range(16)
        assert (
            self.hold in range(8)
            and self.quality in range(8)
            and self.market in range(7)
        )
        assert (
            0 <= self.lead <= 300
            and 0 <= self.br <= 300
            and self.life > 0
            and self.life_b > 0
        )
        assert (
            0 < self.share <= 100
            and 0 <= self.parallel <= 100
            and (0 < self.cap <= 100 or self.cap == 625)
        )
        assert (
            self.both in range(3)
            and self.improve in range(2)
            and self.filter in range(13)
        )
        assert self.start >= 1 and 0 <= self.extra <= 5 and self.fallback in range(4)
        assert not self.fallback == 3 or (self.share == 50 and self.style == 0)
        assert (
            self.style != 0
            or (not self.parallel and not self.filter)
            or self.filter >= 8
        )
        assert (
            self.feasible in (0, 1, 2)
            and self.liquidate in (0, 1)
            and self.cool in (0, 1)
        )
        assert not self.protect or self.liquidate or self.share < 100
        assert self.protect >= 0 and self.setback >= 0
        return self


class Funds(NamedTuple):
    method: int = 0  # 固定、观察期、首名、市场、量价强度、方向组合等
    a: int = 50  # 活跃／高质量时左侧份额
    b: int = 50
    span: int = 4


@dataclass(frozen=True)
class Plan:
    left: Rule
    right: Rule
    funds: Funds = Funds()

    def __post_init__(self):
        self.left.checked()
        self.right.checked()
        w = self.funds
        assert (
            w.method in range(10)
            and min(w.a, w.b) >= 5
            and max(w.a, w.b) <= 95
            and w.span in range(1, 21)
        ) or w == Funds(0, 100, 100)


def side(arm, life=6, **kwargs):
    lead, br, lb, trail, lift, wait = (
        (50, 20, 3, 2, 40, 2),
        (60, 10, 4, 2, 25, 2),
        (50, 0, 4, 3, 25, 2),
        (60, 10, 4, 2, 25, 2),
        (60, 10, 4, 2, 25, 2),
        (50, 0, 4, 3, 0, 0),
    )[arm]
    return Rule(arm, lead, br, life, lb, trail, lift, wait)._replace(**kwargs)


KK = Funds(1, 25, 75, 4)
GK = Funds(1, 75, 25, 4)
NAMES = {
    "v4": "线上 v4",
    "K15W": "K15W",
    "KK4": "双 K 四日",
    "GK4": "G/K 四日",
    "Q": "双 K 5/7 各半",
    "J": "双 K 5/7 慢侧分批",
}
OLD = dict(
    v4=Plan(*[side(5, style=0)] * 2, Funds(0, 100, 100)),
    K15W=Plan(*[side(4, style=0)] * 2, Funds(0, 100, 100)),
    KK4=Plan(side(0, style=0), side(1, style=0), KK),
    GK4=Plan(side(2, style=0), side(0, style=0), GK),
    Q=Plan(side(0, 5, style=0, fallback=1), side(1, 7, style=0, fallback=2)),
    J=Plan(side(0, 5, style=0, fallback=1), side(1, 7, style=0, fallback=3, share=50)),
)


def center(base="Q", style=5, share=100, parallel=0, **kw):
    p = OLD[base]

    def update(r):
        return r._replace(style=style, share=share, parallel=parallel, fallback=0, **kw)

    return Plan(update(p.left), update(p.right), p.funds)


def controls():
    out = {}
    for k in ["Q", "KK4", "GK4"]:
        for name, style, share, par in [
            ("time", 0, 100, 0),
            ("exit", 1, 100, 0),
            ("extend", 3, 100, 0),
            ("weak", 2, 100, 0),
            ("serial", 5, 100, 0),
            ("half", 5, 50, 0),
            ("due", 9, 100, 100),
            ("extra", 8, 100, 100),
            ("all", 5, 100, 100),
            ("part", 5, 50, 50),
            ("swap", 4, 100, 100),
            ("spread", 6, 50, 50),
            ("macro", 7, 50, 50),
            ("always", 10, 100, 100),
        ]:
            out[k + "_" + name] = center(k, style, share, par)
    return out


def items(policy):
    return sorted(policy.items()) if isinstance(policy, dict) else [(0, policy)]


def encode(tag, policy):
    return [
        dict(
            tag=tag,
            effective=day,
            side=j,
            name=d.ARMS[r.arm],
            **r._asdict(),
            **p.funds._asdict(),
        )
        for day, p in items(policy)
        for j, r in enumerate([p.left, p.right])
    ]


def decode(frame):
    out = {}
    for tag, g in frame.groupby("tag", sort=False):
        plans = {}
        for day, v in g.groupby("effective"):
            x = v.sort_values("side")
            assert x.side.tolist() == [0, 1]
            vals = [Rule(*(int(r[k]) for k in Rule._fields)) for _, r in x.iterrows()]
            money = [
                Funds(*(int(r[k]) for k in Funds._fields)) for _, r in x.iterrows()
            ]
            assert money[0] == money[1]
            plans[int(day)] = Plan(*vals, money[0])
        out[tag] = plans[0] if len(plans) == 1 and 0 in plans else plans
    return out


def book(t, policy):
    pairs = items(policy)
    index = (np.searchsorted([k for k, p in pairs], t.day, "right") - 1).astype(
        np.int32
    )
    left = np.array([p.left for k, p in pairs], np.int32)
    right = np.array([p.right for k, p in pairs], np.int32)
    money = np.array([p.funds for k, p in pairs], np.int32)
    return left, right, money, index
