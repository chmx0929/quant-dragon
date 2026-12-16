"""收盘下决定。连续竞价按预定时段分批，保留量价、税费、整手和未卖出余仓。"""

import argparse
from functools import lru_cache
import numpy as np
from ..settings import require
from . import opening, manual, practical, panel, reference
from .common import ROOT, init
from .practical import Case, FIRST

DIR = ROOT / "continuous"
CASES = (
    Case("m1", part=0.05, last_bar=1),
    Case("m5", part=0.05, last_bar=5),
    Case("m15", part=0.05, last_bar=15),
    Case("m30", part=0.05, last_bar=30),
    Case("m15_low", part=0.01, last_bar=15),
    Case("m15_half", part=0.05, last_bar=15, allocation=0.5),
    Case("m15_large", money=5000000, part=0.05, last_bar=15),
    Case("m15_small", money=100000, part=0.05, last_bar=15),
    Case("m15_cost", part=0.05, last_bar=15, slip=0.003),
    Case("m15_late", part=0.05, last_bar=15, start=FIRST),
    Case("m5_late", part=0.05, last_bar=5, start=FIRST),
    Case("m30_late", part=0.05, last_bar=30, start=FIRST),
    Case("m6_15", part=0.05, first_bar=6, last_bar=15),
    Case("pullback", part=0.05, first_bar=6, last_bar=15, response="down"),
    Case("confirm", part=0.05, first_bar=6, last_bar=15, response="up"),
)


@lru_cache(maxsize=96)
def block(lo):
    return np.load(opening.DIR / f"block_{lo:04}.npy", mmap_mode="r")


def match(bars, qty, sell, cap, available, case, day, code, lower, upper):
    if qty <= 0:
        return 0, 0.0, 0.0
    remain = qty
    flow = paid = 0.0
    start = 1 if sell else case.first_bar
    for h in range(start, case.last_bar + 1):
        op, hi, lo, px, vol = bars[h]
        if not vol > 0:
            continue
        # 全天决策固定，不将分钟内价格高低作为预测变量。价格穿越委托边界
        # 或触及不利方向的停板时，不给这一分钟的模拟单分配成交量。
        if sell and round(float(lo), 2) <= lower:
            continue
        if not sell and (round(float(hi), 2) > cap or round(float(hi), 2) >= upper):
            continue
        maximum = case.part * float(vol)
        size = remain if remain <= maximum + 1.0e-9 else 100 * int(maximum / 100)
        if size <= 0:
            continue
        price = min(round(float(hi), 2), max(round(float(lo), 2), float(px)))
        if not sell:
            size = min(
                size,
                practical.request(available - flow - paid, cap, day, code, case.slip),
            )
        if size <= 0:
            continue
        paid += practical.charge(price, size, day, code, sell, case.slip)
        flow += price * size
        remain -= size
        if remain == 0:
            break
    count = qty - remain
    return count, flow / count if count else 0.0, paid


def book_for(ac):
    book = practical.calendar()

    def resolve(p, t, j, case, qty, sell, cap, money):
        if p.halted[t, j] or not p.bounded[t, j] or t < ac.a.begin:
            return 0, 0.0, 0.0
        lo = j // opening.SIZE * opening.SIZE
        bars = block(lo)[j - lo, t - ac.a.begin]
        if case.response and not sell:
            require(case.first_bar > 5, "盘中确认偷看")
            prev = bars[5, 3]
            if not np.isfinite(prev) or (case.response == "up") != (
                prev >= p.open[t, j]
            ):
                return 0, 0.0, 0.0
        return match(
            bars,
            qty,
            sell,
            cap,
            money,
            case,
            p.days[t],
            p.codes[j],
            p.floor[t, j],
            p.ceiling[t, j],
        )

    book.slice = resolve
    return book


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--modes", nargs="+", default=["online", "priority", "strict"])
    cli.add_argument("--kind", default="fixed")
    cli.add_argument("--pool", default="all")
    opt = cli.parse_args()
    init()
    require((opening.DIR / "summary.json").exists(), "尚未覆盖全部分钟")
    ac = manual.Account(panel.assets())
    book = book_for(ac)
    for mode in opt.modes:
        if opt.kind == "fixed":
            choices = [("fixed", reference.control(ac, opt.pool, mode).rule)]
        else:
            ac.attach(mode, opt.pool, opt.kind)
            require((ac.root / "acceptance.json").exists(), "未验收组合")
            choices = practical.candidates(ac)
        practical.study(ac, DIR / opt.pool / opt.kind / mode, book, choices, CASES)


if __name__ == "__main__":
    main()
