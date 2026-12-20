"""当天早上只定申报价，成交估值、卖出触发和下一笔决策分开核对。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from functools import lru_cache
from math import prod

import numpy as np
import pandas as pd

from research.auction_v4_20261219 import paper
from research.auction_v4_20261219.config import DIRECT
from research.auction_v4_20261219.feedback import feedback
from research.auction_v4_20261219.paper_check import prepare, today_bar
from research.regime_v4_20261219.panel import restore

from .accounts import CORE, MAIN, SOFT, L, V, X, Y, daily
from .smooth import AVG, HALF, THRESHOLDS, WINDOWS


@dataclass
class Tape:
    """一行一行接收市场数据。计数截至 T，长期基准截至 T−1。"""

    counts: deque = field(default_factory=lambda: deque(maxlen=60))
    boards: deque = field(default_factory=lambda: deque(maxlen=10))
    old: deque = field(default_factory=lambda: deque(maxlen=5))
    losses: deque = field(default_factory=lambda: deque(maxlen=3))

    def close(self, raw, count, maximum, mature):
        self.losses.append(raw)
        n = sum(self.counts)
        complete = len(self.counts) == 60
        self.counts.append(count)
        self.boards.append(maximum)
        self.old.append(mature)
        cold = complete and 300 * sum(list(self.counts)[-20:]) < 95 * n
        hot = len(self.boards) >= 5 and sum(list(self.boards)[-5:]) >= 60
        aged = len(self.old) == 5 and sum(self.old) >= 60
        hits = sum(
            len(self.boards) >= span and sum(list(self.boards)[-span:]) >= t * span
            for span in WINDOWS
            for t in THRESHOLDS
        )
        return cold, hot, aged, hits, paper.mild(self.losses)


def quantity(tag, hist, atr, enabled, hot, votes):
    mod = tag not in (V, "half_R25") and (enabled or tag == "half_steady")
    m = round(2500 * paper.multiplier(atr, mod))
    if tag in (HALF, "half_R25", "half_steady"):
        m = round(m * 0.5) if hot else m
    elif tag == AVG:
        m = round((m / 2500) * (1.0 - votes / 40.0) * 2500.0)
    elif tag == SOFT and hot:
        m *= 0.5
    base = 1 if len(hist) == 12 and prod(1 + ret for ret in hist) < 1 - 1e-11 else 2
    return base * m / 10000.0


@dataclass
class Book:
    tag: str
    start: int = MAIN
    cash: float = 1.0
    lot: dict | None = None
    request: tuple | None = None
    gains: dict = field(
        default_factory=lambda: {True: deque(maxlen=12), False: deque(maxlen=12)}
    )
    rows: list = field(default_factory=list)

    def update(self, day, previous, candidate, today, flags, enabled):
        if day < self.start:
            return
        cold, hot, aged, hits, calm = flags
        bid = pay = ask = received = trigger = deferred = amount = fraction = profit = (
            0.0
        )
        holding = self.lot
        if self.request is not None:
            prior, idx, lead, budget, rate, rule = self.request
            assert prior == previous and holding is None
            self.request = None
            bar = today(idx)
            # 此处只使用事先锁定的倍率、参考价和上下限；开盘价及最低价仅判定已报订单。
            if bar.allowed and 0 < bar.floor < bar.ref < bar.ceiling < 9999900:
                cap = min(bar.ceiling - 1, (bar.ref * rate - 1) // 10000)
                if cap >= bar.floor:
                    bid = cap
            if bid and bar.tradable and bar.low < bid:
                pay = min(bid, bar.opening if bar.proof else bar.high)
                assert 0 < pay <= bid
                used = budget * pay / bid
                cost = pay * bar.factor * 0.01
                holding = dict(
                    idx=idx,
                    lead=lead,
                    bought=day,
                    age=0,
                    cost=cost,
                    units=used / cost,
                    peak=cost,
                    trigger=False,
                    attempts=0,
                    improve=False,
                    rule=rule,
                )
                self.cash -= used
        elif holding is not None and holding["trigger"]:
            assert holding["bought"] < day
            bar = today(holding["idx"])
            holding["attempts"] += 1
            ask = (
                paper.sell_limit(
                    holding["improve"],
                    holding["attempts"],
                    bar.ref,
                    bar.floor,
                    bar.ceiling,
                )
                or 0
            )
            received = paper.exit_price(bar, ask or None) or 0
            if received:
                assert bar.high > ask and received >= ask
                realized = received * bar.factor * 0.01
                self.cash += realized * holding["units"]
                profit = realized / holding["cost"] - 1
                self.gains[holding["lead"]].append(profit)
                holding = None
            else:
                deferred = 1
        if holding is not None:
            bar = today(holding["idx"])
            holding["age"] += 1
            holding["peak"] = max(bar.mark, holding["peak"])
            amount = bar.mark * holding["units"]
            if not holding["trigger"]:
                exit_kind = paper.trigger(
                    holding["lead"], holding["age"], bar.mark, holding["peak"]
                )
                if exit_kind:
                    trigger = 1 if exit_kind == "mature" else 2
                    holding["trigger"] = True
                    holding["improve"] = trigger == 1 and calm and holding["rule"] != V
        self.lot = holding
        nav = self.cash + amount
        assert self.cash >= -1e-10 and np.isfinite(nav) and nav > 0
        skip = (self.tag == X and hot) or (self.tag == Y and aged)
        if holding is None and candidate and not skip:
            idx, lead, atr = candidate
            fraction = quantity(self.tag, self.gains[lead], atr, enabled, hot, hits)
            cheap = self.tag in (X, Y, SOFT, L) and cold
            rate = (9950 if lead else 10000) - (50 if cheap else 0)
            self.request = (day, idx, lead, nav * fraction, rate, self.tag)
        self.rows.append(
            dict(
                day=day,
                cash=self.cash,
                nav=nav,
                held=int(holding is not None),
                bid1=bid,
                px1=pay,
                ask=ask,
                sold_fen=received,
                order=int(self.request is not None),
                fraction=fraction,
                trigger=trigger,
                deferred=deferred,
                gain=profit,
                bought=int(pay > 0),
                sold=int(received > 0),
                win=int(profit > 1e-11),
            )
        )


def check(a, q, e, z):
    panel = restore(False)
    assert np.array_equal(a.days, panel.days)
    stream = paper.Feedback()
    tape = Tape()
    tags = (*CORE, HALF, AVG, "half_R25", "half_steady")
    books = [Book(tag, s) for tag in tags for s in (MAIN, DIRECT)]
    data = {k: d for k, d in e.groupby("day")}
    prev = 0
    released = []
    signals = []
    for i, current in enumerate(a.days):
        day = int(current)
        row = a.x.frame.iloc[i]
        pick, batch = prepare(panel, row, i)
        assert bool(pick) == bool(a.p[i, 0])
        if pick:
            assert panel.codes[pick[0]] == a.x.stocks[int(abs(a.p[i, 0]))] and pick[
                1
            ] == (a.p[i, 0] > 0)
        universe = panel.f[i]
        v = panel.valid[i] & np.isfinite(universe[:, 7])
        drop = (int((v & (universe[:, 0] < -5)).sum()), int(v.sum()))
        if day in data:
            g = data[day]
            n = len(g)
            mx = g.height.max()
            aged = g.height[g.age >= 60]
            old = int(aged.max()) if len(aged) else 0
            assert mx == row.board
            if day >= MAIN:
                assert n == row["count"]
            else:
                # 2019 年底两来源的部分家数不同，原策略当年仍按价格统计。
                n = int(row["count"])
        else:
            assert day < 20191128
            n = int(row["count"])
            mx = int(row.board)
            old = 0  # 从可逐股重建到最早发单已超过 5 日，不以零初始化发单。
        if a.days[a.days.searchsorted(MAIN) - 60] <= day < MAIN:
            assert z.at[day, "price_count"] == n and z.at[day, "from_price"] == mx
        flags = tape.close(drop, n, mx, old)
        cold, hot, aged, hits, calm = flags
        if day >= MAIN:
            assert hot == z.at[day, "all_hi"] and aged == z.at[day, "old_hi"]
            assert calm == a.calm[i] and cold == a.cool[i]

        @lru_cache(maxsize=None)
        def today(j, t=i):
            return today_bar(panel, t, j)

        fresh = stream.close(day, prev, today, batch)
        for origin, signal, size in fresh:
            assert a.days[i - 12] == origin
            released.append(dict(signal=origin, day=day, count=size, symmetric=signal))
        if pick and day >= MAIN:
            signals.append(
                dict(
                    day=day,
                    code=panel.codes[pick[0]],
                    leader=pick[1],
                    atr=pick[2],
                    enabled=stream.enabled,
                    latest_release=released[-1]["day"] if released else 0,
                    calm=calm,
                    cold=cold,
                    hot=hot,
                    aged=aged,
                    votes=hits,
                )
            )
        for book in books:
            book.update(day, prev, pick, today, flags, stream.enabled)
        prev = day
    f = feedback(a)
    got = pd.DataFrame(released)
    for name in ("signal", "day", "count"):
        np.testing.assert_array_equal(got[name], f[name])
    delta = np.max(abs(got.symmetric.to_numpy() - f.symmetric.to_numpy()))
    assert delta < 1e-10
    checks = []
    for item in books:
        observed = pd.DataFrame(item.rows).set_index("day")
        old = daily(q[item.tag], item.start)
        np.testing.assert_array_equal(old.index, observed.index)
        expected = old[observed.columns]
        error = (expected - observed).abs().max().max()
        if error > 1e-9:
            where = (expected - observed).abs()
            raise ValueError(
                (
                    item.tag,
                    item.start,
                    where[where.max(axis=1) > 1e-9].head(3).to_string(),
                )
            )
        np.testing.assert_allclose(observed, expected, atol=1e-10, rtol=1e-10)
        checks.append(
            dict(
                tag=item.tag,
                start=item.start,
                sessions=len(old),
                orders=old.order.sum(),
                deals=old.sold.sum(),
                deferred=old.deferred.sum(),
                groups=len(got),
                score_error=delta,
                account_error=error,
            )
        )
    return dict(time_audit=pd.DataFrame(checks), signals=pd.DataFrame(signals))
