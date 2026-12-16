"""预先声明离散网格。条件无效时保留坐标和等价映射。"""

from itertools import product

import numpy as np
import pandas as pd

from research.p01.roles import labels, policy
from research.p01.roles.conditioned import GATES

from .settings import OUT, check, csv, save

RANKS = ("insec", "gain", "sector", "conc")
LOW = (3.0, 4.5, 5.0, 5.5, 6.0, 6.5)
HIGH = (9.0, 9.5, 10.5)
GAP = (0.0, 2.0, 3.0, 4.0, 9.5)
POOLS = tuple(range(len(labels.POOLS)))
LEGACY = tuple(range(len(labels.BUYS)))
SELLS = tuple(range(len(labels.SELLS)))
TRAIL = (3, 4, 5, 6, 7)
HOLD = (2, 3, 4, 5, 6)
PROTECT = (0, 1)
STOCK_AXES = {
    "ma": (0, 1, 2),
    "cross": (0, 1, 2),
    "vol": (1.0, 1.1, 1.3),
    "amt": (0.8, 1.0, 1.5),
    "cap": (500, 800, 1200),
    "tail": (0.0, 0.75, 1.5),
    "sent": (30, 40, 50),
    "limit": (40, 50, 60),
}
STOCK0 = (0, 0, 1.1, 1.0, 800, 0.75, 40, 50)
BUY_COLS = ["pool", "gate", "rank", "low", "high", "gap", "legacy", *STOCK_AXES]
SELL_COLS = ["sell", "trail", "hold", "protect", "tp", "sl"]
BUY0 = (12, 4, 0, 5.5, 9.5, 3.0, 0, *STOCK0)
SELL0 = (19, 5, 4, 1, 0, 0)


def strategies():
    """附加买点使用统一价格参数。原 31 买点另以各自的价格规则整组运行。"""
    for pool, gate, rank, low, high, gap in product(
        POOLS, GATES, range(4), LOW, HIGH, GAP
    ):
        yield (pool, gate, rank, low, high, gap, 0, *STOCK0)
    for pool, gate, rank in product(POOLS, LEGACY, range(4)):
        yield (pool, gate, rank, 6.0, 10.5, 9.5, 1, *STOCK0)


def sells():
    for s, tr, h, pr in product(SELLS, TRAIL, HOLD, PROTECT):
        if s == 23:
            for tp, sl in product((5, 8, 12), (3, 5, 7)):
                yield (s, tr, h, pr, tp, sl)
        else:
            yield (s, tr, h, pr, 0, 0)
    # 线上同伴退出同时增加独立固定盈亏线的检验。
    for tr, h, pr, tp, sl in product(TRAIL, HOLD, PROTECT, (5, 8, 12), (3, 5, 7)):
        yield (19, tr, h, pr, tp, sl)


def stock_grid():
    for stock in product(*STOCK_AXES.values()):
        for rank, lo, hi, gap in product(
            range(4), (4.5, 5.5, 6.5), (9.5, 10.5), (2.0, 3.0, 4.0)
        ):
            yield (12, 4, rank, lo, hi, gap, 0, *stock)


def stock_sells():
    for s, tr, h, pr in product((0, 8, 18, 19, 23, 31, 39, 47), TRAIL, HOLD, PROTECT):
        yield (s, tr, h, pr, 8 if s == 23 else 0, 5 if s == 23 else 0)


def grid(name):
    if name == "strategy":
        return np.asarray(list(strategies())), np.asarray(list(sells()), np.int32)
    if name == "stock":
        return np.asarray(list(stock_grid())), np.asarray(list(stock_sells()), np.int32)
    if name == "fixed":
        return np.asarray([BUY0]), np.asarray([SELL0], np.int32)
    raise KeyError(name)


def main():
    check()
    save(
        "dimensions.json",
        dict(
            ranks=RANKS,
            low=LOW,
            high=HIGH,
            gap=GAP,
            stock=STOCK_AXES,
            pool=labels.POOLS,
            gate=labels.BUYS,
            extra=GATES,
            sell=labels.SELLS,
            trail=TRAIL,
            hold=HOLD,
            protect=PROTECT,
            delays=policy.DELAY.tolist(),
            baseline_buy=BUY0,
            baseline_sell=SELL0,
        ),
    )
    for name in ("strategy", "stock"):
        b, s = grid(name)
        print(name, len(b), len(s), len(b) * len(s))
        csv(name + "_sell.csv", pd.DataFrame(s, columns=SELL_COLS))
        pd.DataFrame(b, columns=BUY_COLS).to_parquet(
            OUT / (name + "_buy.parquet"), index=False
        )


if __name__ == "__main__":
    main()
