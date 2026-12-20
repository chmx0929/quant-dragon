"""4/7 的条件、报价和资金控制。只在同样的背景之间做差。选中该结构本身使用了整段历史。"""

from __future__ import annotations

from functools import lru_cache
from itertools import product

import numpy as np

from . import cross, grid
from . import rules as r

KINDS = (
    "fixed",
    "extension",
    "cash_only",
    "early_only",
    "serial",
    "both",
    "part",
    "halfonly",
    "partial",
    "limited",
    "passive",
)
COMPARE = ("serial", "both", "part")
GROUPS = (
    "term",
    "condition",
    "quote",
    "breakout",
    "joint",
    "allocation",
    "cap",
    "exit",
)
# 各组先列连续可比较的坐标，中心平滑不沿机制、特征或配比分类编号移动。
BASIC = (0, 10, 20, 30, 50)
LEADS = (0, 20, 30, 40, 45, 50, 55, 60, 65, 75, 90, 100, 125, 150, 200)
COSTS = (0, 10, 20, 30, 40, 50, 75, 100)


def pair(fast, slow, w):
    return r.Plan(fast, slow, w) if slow.arm == 1 else r.Plan(slow, fast, w)


def parts(model):
    return (
        (model.left, model.right) if model.left.arm == 0 else (model.right, model.left)
    )


def vary(kind, fast):
    if kind == "fixed":
        return fast._replace(style=0, parallel=0)
    if kind == "extension":
        return fast._replace(style=3, parallel=0)
    if kind == "cash_only":
        return fast._replace(style=9)
    if kind == "early_only":
        return fast._replace(style=1)
    if kind == "serial":
        return fast._replace(parallel=0)
    if kind == "both":
        return fast
    if kind == "part":
        return fast._replace(share=50, parallel=50)
    if kind == "halfonly":
        return fast._replace(share=50, parallel=0)
    if kind == "partial":
        return fast._replace(share=50)
    if kind == "limited":
        return fast._replace(cap=625)
    if kind == "passive":
        return fast._replace(style=8)
    raise KeyError(kind)


def main(base="KK4", kind="both", half=True):
    a = r.side(0, 4, **cross.TYPES["alt"])
    b = r.side(
        1 if base == "KK4" else 2,
        7,
        style=0,
        fallback=3 if half else 2,
        share=50 if half else 100,
    )
    return pair(vary(kind, a), b, r.OLD[base].funds)


@lru_cache(None)
def cashbook():
    options = list(range(5, 100, 5))
    out = [r.Funds(0, x, x) for x in options]
    for method in range(1, 10):
        for a, b in product(options, repeat=2):
            if a == b:
                continue
            for span in range(1, 21) if method in (1, 6, 7, 8) else [4]:
                out.append(r.Funds(method, a, b, span))
    assert len(set(out)) == len(out)
    return out


def axes(group):
    if group == "term":
        return dict(
            kind=KINDS,
            split=(0, 1),
            money=range(7),
            fast=range(3, 8),
            slow=range(5, 10),
        ), ("fast", "slow")
    if group == "condition":
        return dict(
            kind=COMPARE,
            split=(0, 1),
            hold=(3, 4, 5),
            quality=(1, 3, 5),
            market=(1, 3, 5),
            start=(1, 2, 3),
            extra=(1, 2),
            strong=(25, 50, 75),
            hurdle=(-15, 0, 15),
            edge=(0, 25, 50),
            surround=(-50, -25, 0),
        ), ("start", "extra", "strong", "hurdle", "edge", "surround")
    if group == "quote":
        return dict(kind=COMPARE, split=(0, 1), a=LEADS, b=LEADS, ab=COSTS, bb=COSTS), (
            "a",
            "b",
            "ab",
            "bb",
        )
    if group == "breakout":
        return dict(
            kind=COMPARE,
            split=(0, 1),
            a=range(2, 7),
            b=range(2, 7),
            ab=range(6),
            bb=range(6),
            x=(0, 1, 2),
            y=(0, 1, 2),
        ), ("a", "b", "ab", "bb")
    if group == "joint":
        return dict(
            kind=COMPARE,
            split=(0, 1),
            money=range(7),
            fast=(3, 4, 5, 6),
            slow=(5, 6, 7, 8),
            a=(40, 50, 60, 70),
            b=(40, 50, 60, 70),
            ab=(0, 20, 50),
            bb=(0, 10, 30),
        ), ("fast", "slow", "a", "b", "ab", "bb")
    if group == "allocation":
        return dict(kind=COMPARE, split=(0, 1), cash=range(len(cashbook()))), ()
    if group == "cap":
        return dict(
            kind=("both",),
            split=(0, 1),
            money=range(7),
            cut=(25, 33, 50, 67, 75, 100),
            buy=(25, 33, 50, 67, 75, 100),
            cap=(50, 60, 625, 70, 75, 80, 90, 100),
            adj=(-25, 0, 15, 25, 50, 75),
            boost=(0, 1),
            region=(0, 1, 2),
        ), ("cut", "buy", "cap", "adj")
    if group == "exit":
        return dict(
            kind=COMPARE,
            split=(0, 1),
            market=(1, 3, 5),
            hold=(3, 4, 5),
            scale=(75, 100, 125),
            strong=(25, 50, 75),
            tier=(0, 1, 2, 3, 4, 5, 6, 7),
            guard=(0, 100, 150, 200),
            price=(0, 10, 25, 40, 60),
            start=range(1, 5),
        ), ("scale", "strong", "guard", "price", "start")
    raise KeyError(group)


def params(group, idx):
    ax, moves = axes(group)
    ids = np.unravel_index(idx, tuple(map(len, ax.values())))
    return {k: v[j] for j, (k, v) in zip(ids, ax.items(), strict=True)}


def build(base, group, x):
    model = main(base, x["kind"], x["split"])
    f, s = parts(model)
    w = model.funds
    if "money" in x:
        w = grid.FUNDS[x["money"]]
    if group in ("term", "joint"):
        f = f._replace(life=x["fast"])
        s = s._replace(life=x["slow"])
    if group in ("quote", "joint"):
        f = f._replace(lead=x["a"], br=x["ab"])
        s = s._replace(lead=x["b"], br=x["bb"])
    elif group == "condition":
        f = f._replace(**{k: v for k, v in x.items() if k not in ("kind", "split")})
    elif group == "allocation":
        w = cashbook()[x["cash"]]
    elif group == "breakout":
        f = f._replace(
            life_b=x["a"],
            trail=x["ab"],
            lift=(0, 40, 65)[x["x"]],
            wait=2 if x["x"] else 0,
        )
        s = s._replace(
            life_b=x["b"],
            trail=x["bb"],
            lift=(0, 25, 50)[x["y"]],
            wait=2 if x["y"] else 0,
        )
    elif group == "cap":
        f = f._replace(
            share=x["cut"],
            parallel=x["buy"],
            cap=x["cap"],
            bid_adj=x["adj"],
            improve=x["boost"],
            both=x["region"],
        )
    elif group == "exit":
        f = f._replace(
            hold=x["hold"],
            market=x["market"],
            filter=x["tier"],
            guard=x["guard"],
            unit=x["scale"],
            lift=x["price"],
            wait=2 if x["price"] else 0,
            strong=x["strong"],
            start=x["start"],
        )
    return pair(f, s, w)


def recover(base, group, idx):
    return build(base, group, params(group, idx))


def setup(base, group):
    ax, moves = axes(group)

    def all_plans():
        for v in product(*ax.values()):
            yield build(base, group, dict(zip(ax, v, strict=True)))

    n = int(np.prod(list(map(len, ax.values()))))
    jobs = np.empty((n, 3), np.int32)
    sides = {}
    weights = {}
    for j, p in enumerate(all_plans()):
        jobs[j, 0] = sides.setdefault(p.left, len(sides))
        jobs[j, 1] = sides.setdefault(p.right, len(sides))
        jobs[j, 2] = weights.setdefault(p.funds, len(weights))
    return np.array(list(sides), np.int32), np.array(list(weights), np.int32), jobs
