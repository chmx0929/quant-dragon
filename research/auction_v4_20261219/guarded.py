"""只在到期时议价。时间从昨日收盘到今日收盘推进，供大批起点及逐单故障演练。"""

from __future__ import annotations
import numpy as np
import pandas as pd
from numba import njit
from research.regime_v4_20261219.engine import quote
from .config import read, base, states, marked, DIRECT, STARTS, MODES, write
from .account import pay, price, sell
from .study import cooling
from .tranches import ledger
from .evaluate import intervals

# 深一档预算比例、买价再低多少基点、卖价基点、有效天数、是否只在到期情形议价。
BASE = (0.0, 50, 25, 0, 0)
RULE = (0.5, 50, 25, 2, 1)
TESTS = {
    "v4": BASE,
    "half": (0.5, 50, 25, 2, 0),
    "mature": RULE,
    "all_bid": (1.0, 50, 25, 2, 1),
    "quarter": (0.25, 50, 25, 2, 1),
    "sell": (0.0, 50, 25, 2, 1),
    "gain": (0.5, 50, 25, 2, 2),
    "loss3": (0.5, 50, 25, 2, 3),
    "trail3": (0.5, 50, 25, 2, 4),
}
COLUMNS = "nav cash drawdown sold win gain held order veto fraction bought deferred verify sid src bid1 bid2 px1 px2 ask sold_fen active trigger reason used qty late".split()
EMPTY = np.zeros((0, 3))


def maturity(pos):
    return pos["days"] >= pos["exit"][0]


def profit(pos):
    return pos["return"] >= 0


def no_stop(pos):
    return pos["return"] >= -0.03


def stable(pos):
    return pos["mark"] > 0.97 * pos["peak"]


GUARDS = (None, maturity, profit, no_stop, stable)


@njit(cache=True)
def march(days, bars, p, cool, calm, lo, hi, rule, mode, shock):
    w, extra, premium, span, guard = rule
    log = np.zeros((hi - lo, 27))
    nav = high = cash = 1.0
    size = np.zeros(2, np.int32)
    returns = np.ones((2, 12))
    lot = order_day = deadline = -1
    symbol = reason = 0
    active = False
    mark = cost = peak = units = fraction = 0.0
    ticks = int(mode in (3, 8))
    margin = int(mode == 5)
    for t in range(lo, hi):
        day = days[t]
        bought = sold = win = deferred = verify = trigger = veto = order = 0
        used = gain = bid1 = bid2 = px1 = px2 = ask = filled = 0.0
        leg = symbol
        src = lot
        use = prior = late = 0
        if order_day >= 0 or lot >= 0:
            if order_day >= 0:
                if t != order_day + 1 or lot >= 0:
                    raise ValueError("重复买入或订单错日")
                leg = int(p[order_day, 0])
                src = order_day
            q = quote(bars, leg, t - src, day)
            ref, op, h, low, upper, lower, fac = (
                q[0],
                q[1],
                q[2],
                q[3],
                q[5],
                q[6],
                q[7],
            )
            valid = 0 < lower < ref < upper < 9999900
            proof = mode == 1 or (
                mode != 7 and q[12] and (mode not in (2, 8) or day >= DIRECT)
            )
            if order_day >= 0:
                if valid and q[9]:
                    share = w if cool[order_day] else 0.0
                    if share < 1.0:
                        bid1, px1 = pay(
                            ref,
                            op,
                            h,
                            low,
                            upper,
                            lower,
                            int(p[src, 1]),
                            proof,
                            ticks,
                            margin,
                        )
                    if share > 0:
                        bid2, px2 = pay(
                            ref,
                            op,
                            h,
                            low,
                            upper,
                            lower,
                            int(p[src, 1]) - int(extra),
                            proof,
                            ticks,
                            margin,
                        )
                    if len(shock) and shock[t, 0]:
                        px1 = px2 = 0.0
                    if len(shock) and (
                        shock[t, 1] == 1
                        or (shock[t, 1] == 3 and not (proof and op < bid2))
                    ):
                        px2 = 0.0
                    if px1 or px2:
                        verify = int(
                            not proof and ((px1 and op < bid1) or (px2 and op < bid2))
                        )
                        qty1 = (1.0 - share) / bid1 if px1 else 0.0
                        qty2 = share / bid2 if px2 else 0.0
                        amount = qty1 * px1 + qty2 * px2
                        cost = peak = amount / (qty1 + qty2) * 0.01 * fac
                        used = cash * fraction * amount
                        units = used / cost
                        cash -= used
                        lot = src
                        symbol = leg
                        bought = 1
                        deadline = -1
                        active = False
                order_day = -1
            elif deadline >= 0 and t >= deadline:
                if t < lot + 2:
                    raise ValueError("T+1 保护")
                late = t - deadline
                use = int(active)
                prior = reason
                if valid:
                    ask = price(
                        1 if active else 0,
                        int(premium),
                        int(span),
                        0,
                        late,
                        cost,
                        mark,
                        ref,
                        lower,
                        upper,
                    )
                    # 1 为整张卖单失效，2 只对新增的提价卖单施压，3 只对无法证明开盘成交者施压。
                    fail = shock[t, 2] if len(shock) else 0
                    if (
                        fail == 0
                        or (fail == 2 and ask == lower)
                        or (fail == 3 and proof and op > ask)
                    ):
                        filled = sell(q, ask, proof, ticks, margin, mode == 6)
                if filled:
                    verify = int(not proof and op > ask)
                    proceeds = filled * 0.01 * fac
                    cash += proceeds * units
                    gain = proceeds / cost - 1
                    side = int(symbol < 0)
                    returns[side, size[side] % 12] = 1 + gain
                    size[side] += 1
                    win = int(gain > 1e-11)
                    sold = 1
                    lot = deadline = -1
                    symbol = reason = 0
                    units = 0.0
                else:
                    deferred = 1
        value = 0.0
        if lot >= 0:
            mark = q[8]
            if mark <= 0 or not np.isfinite(mark):
                raise ValueError("持仓无估值")
            peak = max(peak, mark)
            value = units * mark
            if deadline < 0:
                if t - lot >= p[lot, 2]:
                    trigger = 1
                elif p[lot, 3] > 0 and mark <= peak * (1.0 - p[lot, 3] * 0.01 + 1e-11):
                    trigger = 2
                if trigger:
                    reason = trigger
                    deadline = t + 1 + int(mode == 4)
                    active = (
                        span > 0
                        and calm[t]
                        and (
                            guard == 0
                            or (guard == 1 and trigger == 1)
                            or (guard == 2 and mark >= cost)
                            or (guard == 3 and mark >= 0.97 * cost)
                            or (guard == 4 and mark > 0.97 * peak)
                        )
                    )
        nav = cash + value
        if not (np.isfinite(nav) and nav > 0 and cash >= -1e-10):
            raise ValueError("净值异常")
        high = max(high, nav)
        if lot < 0:
            veto = int(p[t, 9])
            if p[t, 0]:
                side = int(p[t, 0] < 0)
                gross = 1.0
                if size[side] >= 12:
                    for i in range(size[side] - 12, size[side]):
                        gross *= returns[side, i % 12]
                fraction = p[t, 6] if gross < 1.0 - 1e-11 else p[t, 5]
                order = 1
                order_day = t
        row = (
            nav,
            cash,
            1 - nav / high,
            float(sold),
            float(win),
            gain,
            float(int(lot >= 0)),
            float(order),
            float(veto),
            fraction if order else 0.0,
            float(bought),
            float(deferred),
            float(verify),
            float(leg),
            float(src),
            bid1,
            bid2,
            px1,
            px2,
            ask,
            filled,
            float(use),
            float(trigger),
            float(prior),
            used,
            units,
            float(late),
        )
        for j in range(27):
            log[t - lo, j] = row[j]
    return log


class History:
    def __init__(self, early=False):
        self.x = x = read(early)
        self.p = base(x)
        self.days = x.days
        self.cool = cooling(x.frame["count"])
        self.calm = states(x)[:, 14] < 0

    def run(self, s, rule=RULE, mode="matched", stop=None, shock=EMPTY):
        lo, hi = self.days.searchsorted([s, stop or 20270101])
        assert lo < hi and len(shock) in (0, len(self.days)) and mode != "firstbar"
        return march(
            self.days,
            self.x.bars,
            self.p,
            self.cool,
            self.calm,
            lo,
            hi,
            np.array(rule, float),
            MODES.index(mode),
            shock,
        )

    def frame(self, s, rule=RULE, mode="matched", stop=None, shock=EMPTY):
        a = self.run(s, rule, mode, stop, shock)
        k = self.days.searchsorted(s)
        return pd.DataFrame(
            a, index=self.days[k : k + len(a)], columns=COLUMNS
        ).rename_axis("day")


def check():
    rows, trades, tickets, years = [], [], [], []
    for early in (False, True):
        a = History(early)
        for tag, r in TESTS.items():
            weights = (r[0], float(r[3] > 0))
            for s in STARTS[-1:] if early else STARTS[:-1]:
                for mode in (*MODES[:-1], "minute", "repair"):
                    record = dict(tag=tag, start=s, mode=mode)
                    if mode in (
                        "matched",
                        "direct",
                        "open",
                        "miss",
                        "minute",
                        "repair",
                    ):
                        minute = mode == "matched" and s >= 20200101
                        f, tr, ts, state = ledger(
                            a.x, a.p, s, weights, mode, minute, allow=GUARDS[r[4]]
                        )
                        if minute:
                            record.update(
                                mark_dd=state["mark_dd"],
                                worst_dd=state["worst_dd"],
                                worst_day=state["worst_day"],
                                coverage=state["matched"],
                                exposed=state["days"],
                            )
                        if (
                            mode == "matched"
                            and tag in ("v4", "mature", "gain", "loss3", "all_bid")
                            and s in (20200101, 20110101, DIRECT)
                        ):
                            years.extend(dict(**record, **j) for j in intervals(f))
                        if (
                            mode == "matched"
                            and s in (20200101, 20110101)
                            and tag in ("v4", "mature", "gain", "loss3")
                        ):
                            trades.extend(dict(tag=tag, start=s, **row) for row in tr)
                            if tag == "mature":
                                tickets.extend(dict(start=s, **row) for row in ts)
                    if mode not in ("minute", "repair"):
                        g = a.frame(s, r, mode)
                        if mode in ("matched", "direct", "open", "miss"):
                            cols = [k for k in f if k != "verify"]
                            np.testing.assert_allclose(
                                g[cols], f[cols], rtol=1e-9, atol=1e-10
                            )
                            record["error"] = np.max(
                                np.abs(g[cols].to_numpy() - f[cols].to_numpy())
                            )
                        f = g
                    rows.append(dict(**record, **marked(f)))
    write("guard_trades", trades)
    write("guard_tickets", tickets)
    write("guard_yearly", years)
    h = write("guard", rows)
    print("独立核对", h.error.count(), h.error.max())
    print(
        h[(h.start == 20200101) & (h["mode"] == "matched")][
            ["tag", "n", "w", "gain", "dd", "deferred", "mark_dd", "worst_dd"]
        ]
        .round(5)
        .to_string(index=False)
    )


if __name__ == "__main__":
    check()
