"""以原始面板逐日喂入纯 Python 影子观察与账户，不从交易明细恢复状态。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from functools import lru_cache
from statistics import fmean
import math

import numpy as np
import pandas as pd

from research.regime_v4_20261219.panel import restore, cfg, model

from . import paper
from .guarded import History
from .config import STARTS, write, table
from .single import strategies


def today_bar(p, i, j):
    a = p.arrays

    def price(key):
        q = a[key][i, j]
        return int(q) if np.isfinite(q) else 0

    close = p.f[i, j, 8]
    return paper.Bar(
        price("ref"),
        price("open"),
        price("high"),
        price("low"),
        int(round(float(close) * 100)) if np.isfinite(close) else 0,
        price("ceil"),
        price("floor"),
        float(a["factor"][i, j]),
        float(a["mark"][i, j]),
        bool(a["allowed"][i, j]),
        bool(a["sale"][i, j]),
        bool(a["executable"][i, j]),
        bool(a["auction"][i, j]),
    )


def premove(p, i, j):
    if i < 13:
        return None
    a = p.arrays
    return paper.atr(
        [
            (
                int(a["ref"][t, j]),
                int(a["open"][t, j]),
                int(a["high"][t, j]),
                int(a["low"][t, j]),
                float(p.f[t, j, 8]),
            )
            for t in range(i - 13, i + 1)
        ]
    )


def prepare(p, m, i):
    """市场门和技术首名独立重算。门已关时不生成假想观测批次，空仓与否不影响市场观察。"""
    lead = m.above20 >= 0.5
    active = (
        (m.score >= 70 and m["count"] >= 80)
        if lead
        else (m.advance > 0.5 and m.market_vol > 1.10)
    )
    if not active or p.days[i] < 20110101:
        return None, None
    best, _, _, d = model._rank_parts(
        p.f[i], p.eligible[i], cfg.LEADER if lead else cfg.BREAKOUT
    )
    candidates = np.flatnonzero(d["technical"])

    def high(j):
        return not lead or p.f[i, j, 12] >= 5.0

    group = paper.tail_group(
        int(p.days[i]),
        lead,
        [(int(j), premove(p, i, j)) for j in candidates if j != best and high(j)],
    )
    if best < 0 or not high(best):
        return None, group
    assert p.eligible[i, best]
    return (int(best), bool(lead), premove(p, i, best)), group


@dataclass
class Lot:
    entry: int
    idx: int
    leader: bool
    cost: float
    units: float
    peak: float
    age: int = 0
    reason: str = ""
    improved: bool = False
    attempts: int = 0


@dataclass
class Account:
    start: int
    tag: str
    cash: float = 1.0
    peak: float = 1.0
    branches: dict = field(
        default_factory=lambda: {True: deque(maxlen=12), False: deque(maxlen=12)}
    )
    order: tuple | None = None
    position: Lot | None = None
    rows: list = field(default_factory=list)
    tickets: list = field(default_factory=list)
    scores: deque = field(default_factory=lambda: deque(maxlen=20))

    def settle(self, day, source, candidate, quotes, calm, enabled, releases):
        if day < self.start:
            return
        if self.tag == "fresh":
            self.scores.extend(v for signal, v, _ in releases if signal >= self.start)
            enabled = len(self.scores) == 20 and fmean(self.scores) > 0.0
        bid = price = ask = paid = trigger = check = deferred = won = bought = sold = 0
        gain = used = amount = fraction = 0.0
        pos = self.position
        j = None
        if self.order:
            prior, j, side, preload = self.order
            assert prior == source and pos is None
            b = quotes(j)
            result = paper.entry(side, b)
            if b.allowed:
                bid = paper.buy_limit(side, b.ref, b.floor, b.ceiling) or 0
            if result:
                assert result[0] == bid and b.low < bid
                price = result[1]
                cost = price * b.factor / 100.0
                used = preload * price / bid
                pos = Lot(day, j, side, cost, used / cost, cost)
                self.cash -= used
                bought = 1
                check = int(not b.proof and b.opening < bid)
            self.order = None
        elif pos:
            j = pos.idx
            b = quotes(j)
            if pos.reason:
                assert pos.entry < day and pos.age >= 1
                pos.attempts += 1
                limit = paper.sell_limit(
                    pos.improved, pos.attempts, b.ref, b.floor, b.ceiling
                )
                ask = limit or 0
                paid = paper.exit_price(b, limit) or 0
                if paid:
                    assert b.high > ask
                    proceeds = paid * b.factor / 100.0
                    self.cash += proceeds * pos.units
                    gain = proceeds / pos.cost - 1
                    won = int(gain > paper.EPS)
                    self.branches[pos.leader].append(gain)
                    sold = 1
                    check = int(not b.proof and b.opening > ask)
                    pos = None
                else:
                    deferred = 1
        if pos:
            mark = quotes(pos.idx).mark
            assert mark > 0 and math.isfinite(mark)
            amount = pos.units * mark
            pos.age += 1
            pos.peak = max(pos.peak, mark)
            if not pos.reason:
                pos.reason = paper.trigger(pos.leader, pos.age, mark, pos.peak)
                if pos.reason:
                    trigger = 1 if pos.reason == "mature" else 2
                    pos.improved = bool(
                        self.tag not in ("v4", "D20half") and calm and trigger == 1
                    )
        self.position = pos
        nav = self.cash + amount
        assert self.cash >= -1e-9 and nav > 0
        self.peak = max(nav, self.peak)
        if pos is None and candidate:
            code, lead, atr = candidate
            active = bool(
                self.tag in ("steady", "steady95")
                or (self.tag in ("D20half", "hybrid", "reserve", "fresh") and enabled)
            )
            shrink = self.tag in ("reserve", "steady95")
            bp = paper.budget_bp(self.branches[lead], atr, active, shrink)
            fraction = bp / 10000
            self.order = (day, code, lead, fraction * nav)
        if bid or ask:
            self.tickets.append(
                dict(day=day, symbol=j, bid=bid, price=price, ask=ask, sold=paid)
            )
        self.rows.append(
            dict(
                day=day,
                nav=nav,
                cash=self.cash,
                held=int(pos is not None),
                drawdown=1 - nav / self.peak,
                sold=sold,
                win=won,
                gain=gain,
                order=int(self.order is not None),
                fraction=fraction,
                bought=bought,
                deferred=deferred,
                verify=check,
                bid1=bid,
                px1=price,
                ask=ask,
                sold_fen=paid,
                trigger=trigger,
                used=used,
            )
        )


def forward(early):
    a = History(early)
    starts = STARTS[-1:] if early else STARTS[:-1]
    tags = ("v4", "R25", "D20half", "hybrid", "reserve", "steady", "steady95", "fresh")
    actors = [Account(s, k) for s in starts for k in tags]
    p = restore(early)
    state = paper.Feedback()
    tail = deque(maxlen=3)
    checks, groups, audit = [], [], []
    previous = 0
    for i, value in enumerate(p.days):
        day = int(value)
        q = p.f[i]
        valid = p.valid[i] & np.isfinite(q[:, 7])
        tail.append((int((valid & (q[:, 0] < -5)).sum()), int(valid.sum())))
        # 2010 年仅作预热，前 60 日没有已满 60 个有效报价日的截面。实际回放期必须严格核验。
        calm = paper.mild(tail) if day >= 20110101 else False
        m = a.x.frame.iloc[i]
        candidate, new = prepare(p, m, i)

        def reader(t):
            @lru_cache(None)
            def get(j):
                return today_bar(p, t, j)

            return get

        quotes = reader(i)
        release = state.close(day, previous, quotes, new)
        for signal, score, n in release:
            groups.append(dict(signal=signal, day=day, count=n, symmetric=score))
        if day >= 20110101:
            assert calm == a.calm[i], (day, tuple(tail), calm, a.calm[i])
            assert bool(candidate) == bool(a.p[i, 0])
            if candidate:
                code, lead, y = candidate
                assert a.x.stocks[abs(int(a.p[i, 0]))] == p.codes[code] and lead == (
                    a.p[i, 0] > 0
                )
                checks.append(
                    dict(
                        day=day,
                        code=p.codes[code],
                        atr=y,
                        enabled=state.enabled,
                        score=fmean(state.scores)
                        if len(state.scores) == 20
                        else np.nan,
                        calm=calm,
                    )
                )
            for actor in actors:
                actor.settle(
                    day, previous, candidate, quotes, calm, state.enabled, release
                )
        previous = day
    standard = table("peer_states")
    v = standard[standard.day.between(a.days[0], a.days[-1])]
    actual = pd.DataFrame(groups)
    for k in ("day", "signal", "count"):
        np.testing.assert_array_equal(v[k], actual[k])
    np.testing.assert_allclose(v.symmetric, actual.symmetric, rtol=1e-10, atol=1e-11)
    lookup = {s: strategies(a, s) for s in starts}
    for actor in actors:
        frame = pd.DataFrame(actor.rows).set_index("day")
        h, r, _ = lookup[actor.start][actor.tag]
        x = h.frame(actor.start, r)
        np.testing.assert_array_equal(frame.index, x.index)
        error = (x[frame.columns] - frame).abs()
        if error.max().max() > 1e-9:
            print(
                actor.start,
                actor.tag,
                error.loc[error.max(axis=1) > 1.0e-9].head(3).to_string(),
            )
        np.testing.assert_allclose(frame, x[frame.columns], rtol=2.0e-10, atol=1.0e-10)
        audit.append(
            dict(
                start=actor.start,
                tag=actor.tag,
                n=len(x),
                quotes=len(actor.tickets),
                signals=len(checks),
                group_n=len(v),
                score_error=np.max(
                    np.abs(v.symmetric.to_numpy() - actual.symmetric.to_numpy())
                ),
                error=error.max().max(),
                gain=frame.nav.iloc[-1] - 1,
                dd=frame.drawdown.max(),
            )
        )
    return checks, audit


if __name__ == "__main__":
    c0, a0 = forward(True)
    c1, a1 = forward(False)
    write("paper_signals", c0 + c1)
    z = write("paper_validation", a0 + a1)
    print(
        "账户",
        len(z),
        "账户日",
        z.n.sum(),
        "指令",
        z.quotes.sum(),
        "最大差异",
        z.error.max(),
    )
