"""双 K 两个单仓的离散交易参数。旧仓的规则在该笔信号日冻结。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import NamedTuple

import numpy as np


class Side(NamedTuple):
    arm: int = 0
    lead: int = 50  # 1 领涨折让，基点
    br: int = 20  # 2 突破折让，基点
    life: int = 4  # 3 领涨基准触发日，含买日
    life_b: int = 3  # 4 突破基准触发日
    trail: int = 2  # 5 突破成本或收盘峰值回落，百分点
    lift: int = 40  # 6 平静期卖价上浮，基点
    wait: int = 2  # 7 提价有效期，按原应卖日起
    style: int = 1  # 8 0 不续，1 每日，2 阶梯，3 定期，4 混合，5-9 见 decisions.py
    hold: int = 7  # 9 持仓强度
    market: int = 5  # 10 市况
    h: int = 15  # 11 持仓门，按分
    m: int = -10  # 12 市况门，按分
    extra: int = 4  # 13 额外最多几晚
    step: int = 20  # 14 逐级提高或分级的分差
    scope: int = 2  # 15 0 领涨 1 突破 2 两支
    protect: int = 200  # 16 峰值达到的波幅倍数，百分之一倍
    fall: int = 0  # 17 启动后从峰值回撤多少波幅
    cold: int = 0  # 18 利润保护要求市况低于此值
    share: int = 0  # 19 领涨第一份比例。突破不拆。
    first: int = 4  # 20 首份最早日期
    second: int = 5  # 21 另一份最早三日转弱日期
    back: int = 3  # 22 再看几天前收盘
    method: int = 1  # 23 首份触发，1 原慢侧 2 离峰 3 转弱 4 固定 5 弱市 6 回吐
    stop: int = 0  # 24 相对实际成本的止损，百分之一信号波幅
    mult: int = 100  # 25 额度倍率，百分比
    price: int = 0  # 26 变动折扣，基点
    valid: int = 0  # 27 变动折扣的判断
    alt: int = -1  # 28 突破额外上限，-1 跟领涨

    def checked(self):
        assert (
            self.arm in range(7) and min(self.lead, self.br, self.lift, self.wait) >= 0
        )
        assert (
            min(self.life, self.life_b) > 0
            and self.trail >= 0
            and self.scope in range(3)
        )
        assert (
            self.style in range(10)
            and self.market in range(11)
            and self.hold in range(13)
        )
        assert self.extra >= 0 and self.step >= 0 and self.alt >= -1
        assert 0 <= self.share < 100 and self.method in range(1, 7)
        assert (
            self.first >= 1 and self.second > self.back >= 1 and self.valid in range(8)
        )
        assert self.mult > 0 and self.protect >= 0 and self.fall >= 0
        return self


class Fund(NamedTuple):
    span: int = 10  # 首名历史不含信号日，21/22 表示多窗
    power: int = 35  # 快侧资金偏离中点的上限
    width: int = 40  # 市场过渡半宽，0 为硬门
    market: int = 1  # M1 为原 L35
    method: int = 0  # 0 原信号活跃度、1 仅市况、2 仅信号、3 等权合成等
    center: int = 50
    base: int = 0  # 市场分的中点


FAST = Side()
SLOW = Side(
    arm=1, lead=60, br=10, life=7, life_b=4, lift=25, style=0, protect=0, share=50
)


@dataclass(frozen=True)
class Plan:
    left: Side = FAST
    right: Side = SLOW
    funds: Fund = Fund()

    def __post_init__(self):
        self.left.checked()
        self.right.checked()
        f = self.funds
        assert 1 <= f.span <= 22 and 0 <= f.market <= 10 and 0 <= f.width
        assert f.method in range(10) and 5 <= f.center <= 95 and abs(f.power) <= 45
        # 右侧为零仅用于取消分批的对照，正式搜索和入选表另验大于零。
        assert self.left.share == 0

    def change(self, left=None, right=None, funds=None):
        return replace(
            self,
            left=self.left._replace(**(left or {})),
            right=self.right._replace(**(right or {})),
            funds=self.funds._replace(**(funds or {})),
        )


C35 = Plan()
C45 = Plan(FAST._replace(h=0), SLOW._replace(lead=50), Fund(power=45))
OFF = {"C35": C35, "C45": C45}
DIM = 2 * len(FAST) + len(C35.funds)
COLUMNS = [f"{leg}_{k}" for leg in ("fast", "slow") for k in FAST._fields] + [
    f"fund_{k}" for k in C35.funds._fields
]


def vector(p):
    return np.array([*p.left, *p.right, *p.funds], np.int32)


def parse(v):
    x = [int(b) for b in v]
    n = len(FAST)
    return Plan(Side(*x[:n]), Side(*x[n : n * 2]), Fund(*x[n * 2 :]))


def schedule(p):
    return sorted(p.items()) if isinstance(p, dict) else [(0, p)]


def book(t, p):
    parts = schedule(p)
    which = np.searchsorted([k for k, _ in parts], t.day, "right") - 1
    assert which.min() >= 0
    return np.array([vector(k) for _, k in parts]), which.astype(np.int32)


def save(tag, p):
    return [
        dict(tag=tag, effective=day, **dict(zip(COLUMNS, vector(v), strict=True)))
        for day, v in schedule(p)
    ]


def load(f):
    names = {}
    for k, g in f.groupby("tag", sort=False):
        assert not g.effective.duplicated().any()
        p = {int(v.effective): parse(v[COLUMNS]) for _, v in g.iterrows()}
        names[k] = p[0] if len(p) == 1 and 0 in p else p
    return names
