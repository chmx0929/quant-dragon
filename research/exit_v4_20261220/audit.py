"""逐份委托的第二套实现。直接在两个钱包转账，清仓时才确定整笔交易的合并胜负。"""

from __future__ import annotations

from collections import defaultdict
from math import log, log1p, prod

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import audit as original

from . import design as d
from . import engine as e

EPS = 1.0e-11


def at(p, day):
    if isinstance(p, dict):
        return p[max(k for k in p if k <= day)]
    return p


def target(t, i, p):
    active = bool((t.code[max(0, i - p.span) : i] >= 0).any())
    return (p.middle + (p.shift if active else -p.shift)) / 100.0


def amplitude(t, i, c):
    rows = t.bars[max(i - 9, 0) : i + 1, c, :5]
    if len(rows) < 10 or np.min(rows) <= 0:
        return 0.0
    return sum((max(x[2], x[0]) - min(x[3], x[0])) / x[0] for x in rows) * 10.0


def decide(x, t, i, bump):
    p = x["params"]
    age = i - x["start"]
    price = t.bars[i, x["c"], 8]
    top = x["high"]
    unit = 0.01 * (x["range"] if p.scaled else 1.0)
    over = price / x["basis"] - 1.0
    peak = top / x["basis"] - 1.0
    retreat = 1.0 - price / top
    until = p.life_b if x["leg"] else max(1, p.life + (bump if abs(bump) < 100 else 0))
    finished = age >= until
    better = finished and bool(t.calm[i]) and p.wait > 0
    if x["leg"] and p.trail_b and retreat >= p.trail_b * 0.01 - EPS:
        return "break_draw", better
    if x["active"]:
        if unit:
            if p.stop and over <= -p.stop * unit + EPS:
                return "stop", False
            if p.take and over >= p.take * unit - EPS:
                return "profit", False
            if peak >= p.lock * unit - EPS:
                if p.state == 3 and over <= EPS:
                    return "breakeven", False
                if p.pull and retreat >= p.pull * unit - EPS:
                    return "trail", False
        rising = price > t.bars[i - 1, x["c"], 8] * (1.0 + EPS)
        if p.state == 1 and rising and age < until + 2:
            finished = False
        if p.state == 2 and not rising and age == until - 1:
            return "red", False
    if finished:
        return "expiry", better
    if not x["leg"] and 0 < p.clock < 8 and age >= p.start:
        path = np.r_[x["basis"], t.bars[x["start"] + 1 : i + 1, x["c"], 8]]
        n = p.lookback
        why = False
        if p.clock == 1 and age >= n:
            why = max(path[:-n]) * (1.0 + EPS) >= max(path)
        if p.clock == 2 and age >= n:
            why = price <= path[-n - 1] * (1.0 + EPS)
        if p.clock == 3 and age >= n:
            why = price <= np.mean(path[-n - 1 : -1]) * (1.0 + EPS)
        if p.clock == 4:
            why = t.code[i] >= 0 and over <= EPS
        if p.clock == 5:
            why = t.code[i] >= 0 and retreat > EPS
        if p.clock == 6:
            why = t.skip[i] or not t.calm[i]
        if p.clock == 7:
            why = (
                x["range"] > 0
                and np.abs(np.diff(path) / path[:-1]).sum()
                >= n * x["range"] / 100.0 - EPS
            )
        if why:
            labels = (
                "stall",
                "drift",
                "mean",
                "opportunity_loss",
                "opportunity_fade",
                "risk",
                "activity",
            )
            return labels[p.clock - 1], bool(p.clock_lift and t.calm[i] and p.wait)
    return "", False


def trim(x, slice_, t, i):
    p = x["params"]
    age = i - x["start"]
    unit = 0.01 * (x["range"] if p.scaled else 1.0)
    profit = t.bars[i, x["c"], 8] / x["basis"] - 1.0
    if not x["leg"] and p.clock >= 8:
        closes = t.bars[x["start"] + 1 : i + 1, x["c"], 8]
        seen = age >= p.start and t.code[i] >= 0 and 1 - closes[-1] / x["high"] > EPS
        below = (
            age >= max(p.start, p.lookback) + 1
            and closes[-1] / closes[-1 - p.lookback] - 1 <= EPS
        )
        improve = bool(p.clock_lift and p.wait and t.calm[i])
        if p.clock == 8:
            if slice_ == 0 and seen:
                return "opportunity_fade", improve
            if slice_ == 2 and below:
                return "drift", improve
        if p.clock == 9 and any((seen, below)):
            return "any_close", improve
        if p.clock == 10 and all((seen, below)):
            return "both_close", improve
        return "", False
    if slice_ == 0:
        if unit and p.loss1 and profit <= -p.loss1 * unit + EPS:
            return "trim_down", False
        win, age0 = p.win1, p.day1
    elif slice_ == 1:
        win, age0 = p.win2, p.day2
    else:
        return "", False
    if unit and win and profit >= win * unit - EPS:
        return "trim_up", False
    if age0 and age >= age0:
        return "time", bool(p.time_lift and t.calm[i] and p.wait)
    return "", False


def order(env, x, i, part, mode, fail, adj, wallet):
    t = env.t
    c = x["c"]
    row = t.bars[i, c]
    buy = part is None
    day = t.day[i]
    quote, price, opening, depth = original.price(
        env.a, day, i, c, row, buy, adj, "joint" if mode == "joint_late" else mode, fail
    )
    record = dict(
        wallet=wallet,
        day=day,
        signal=x["signal"],
        leg=x["leg"],
        symbol=x["symbol"],
        action="buy" if buy else "sell",
        part=-1 if buy else part["part"],
        ratio=1.0 if buy else part["ratio"],
        age=i - x["start"],
        decided=x["signal"] if buy else t.day[part["decision"]],
        due=day if buy else t.day[part["due"]],
        why="order" if buy else part["why"],
        trigger_age=0 if buy else part["decision"] - x["start"],
        bp=adj if adj is not None else -1,
        quote=quote,
        px=price,
        ref=row[0],
        open=row[1],
        high=row[2],
        low=row[3],
        upper=row[5],
        floor=row[6],
        depth=depth,
        opening=opening,
        direct=bool(opening and day >= d.b.R),
        support=bool(row[12]),
        fail=int(fail),
    )
    if price > 0:
        assert row[3] <= price <= row[2] and (row[3] < quote if buy else row[2] > quote)
        if not buy:
            assert i > x["start"] + 1 and price >= quote and day > record["decided"]
        else:
            assert price <= quote and i == x["start"] + 1
    return record


def parts(p, leg):
    active = bool(p.where == 1 or p.where == 2 * leg)
    split = (p.first, p.second, 100 - p.first - p.second) if active else (0, 0, 100)
    return active, [
        dict(part=j, ratio=v / 100, due=None, why="", better=False)
        for j, v in enumerate(split)
        if v
    ]


class Wallet:
    def __init__(self, ix, cash):
        self.ix = ix
        self.cash = cash
        self.closed = defaultdict(list)
        self.plan = None
        self.x = None
        self.count = 0

    @property
    def value(self):
        return self.cash + (self.x["value"] if self.x else 0.0)

    def morning(self, env, i, mode, ev, orders, closed, triggers, marks, partial=None):
        t = env.t
        day = t.day[i]
        used = release = 0.0
        delayed = False
        x = self.x or self.plan
        if x is None:
            return used, release, delayed
        before = x.get("value", 0.0)
        p = x["params"]
        c = x["c"]
        row = t.bars[i, c]
        if self.plan is not None:
            assert self.x is None and i == x["start"] + 1
            self.plan = None
            fail = ev[i, 0] in (-1, c + 1) or (
                mode == "lateAll" and self.count % 5 == 0
            )
            req = order(
                env,
                x,
                i,
                None,
                mode,
                fail,
                p.breakout if x["leg"] else p.leader,
                self.ix,
            )
            orders.append(req)
            if not req["px"]:
                return used, release, delayed
            used = x["amount"] * req["px"] / req["quote"]
            if partial is not None:
                req["fraction"] = partial(req)
                assert 0.0 < req["fraction"] <= 1.0
                used *= req["fraction"]
            assert used <= self.cash + 1.0e-10
            self.cash -= used
            basis = req["px"] * row[7] / 100.0
            active, slots = parts(p, x["leg"])
            x.update(
                cost=used,
                buy=day,
                bid=req["quote"],
                entry=req["px"],
                basis=basis,
                high=basis,
                units=used / basis,
                value=used,
                active=active,
                slots=slots,
                received=0.0,
                sold=0.0,
                sales=[],
                by_six=0.0,
                on_six=0.0,
                by_time=0.0,
                dyn=0.0,
            )
            self.x = x
        else:
            lag = int(mode in ("late", "lateAll", "joint_late"))
            had_receipts = x["sold"] > EPS
            final = next(
                (part["due"] for part in x["slots"] if part["part"] == 2), None
            )
            dual = not x["leg"] and p.clock == 8
            morning = [part["due"] for part in x["slots"]]
            for part in list(x["slots"]):
                due = part["due"]
                if due is None or i < due + lag:
                    continue
                assert i > x["start"] + 1
                defect = ev[i, 2]
                early = part["part"] < 2 and (final is None or due < final)
                end_batch = part["part"] == 2
                last_due = due == final
                if dual:
                    # 以下只看今天开市前尚存的指令，同一日的成交顺序不能影响故障类别。
                    early = any(v is None or v > due for v in morning)
                    end_batch = last_due = not early
                fail = ev[i, 1] in (-1, c + 1) or (
                    i == due + lag
                    and (
                        defect == 3
                        or (defect == 1 and early)
                        or (defect == 2 and end_batch and had_receipts)
                        or (defect == 4 and not x["leg"])
                        or (defect == 5 and x["leg"] == 1)
                        or (
                            defect in (6, 7)
                            and not x["leg"]
                            and last_due
                            and had_receipts == (defect == 7)
                        )
                        or (
                            defect in (8, 9)
                            and not x["leg"]
                            and part["decision"] - x["start"]
                            == (2 if defect == 8 else 6)
                        )
                    )
                )
                adj = p.lift if part["better"] and i < due + p.wait else None
                req = order(env, x, i, part, mode, fail, adj, self.ix)
                orders.append(req)
                if not req["px"]:
                    delayed = True
                    continue
                ratio = part["ratio"]
                if partial is not None:
                    # 每个原始卖出批次只假设首个可成交日部分执行一次。
                    # 剩余股数次日重报，保留到期、提价期限和原来持仓资格。
                    req["fraction"] = 1.0 if part.get("residual") else partial(req)
                    assert 0.0 < req["fraction"] <= 1.0
                    ratio *= req["fraction"]
                if ratio < part["ratio"]:
                    part["ratio"] -= ratio
                    part["residual"] = True
                    delayed = True
                else:
                    x["slots"].remove(part)
                money = x["units"] * ratio * req["px"] * row[7] / 100.0
                x["received"] += money
                x["sales"].append(day)
                x["sold"] += ratio
                if req["trigger_age"] == 6:
                    x["by_six"] += ratio
                if req["age"] == 6:
                    x["on_six"] += ratio
                if part["why"] == "time":
                    x["by_time"] += ratio
                if part["why"] not in ("time", "expiry"):
                    x["dyn"] += ratio
                release += money
            self.cash += release
        remaining = sum(part["ratio"] for part in x["slots"])
        assert abs(remaining + x["sold"] - 1) < EPS
        x["value"] = x["units"] * remaining * row[8]
        marks.append(
            dict(
                day=day,
                wallet=self.ix,
                buy=x["buy"],
                signal=x["signal"],
                symbol=x["symbol"],
                leg=x["leg"],
                change=x["value"] - before + release - used,
                used=used,
                release=release,
                value=x["value"],
                remaining=remaining,
                cost=x["cost"],
                age=i - x["start"],
                carried=before,
                quantity=x["units"],
                basis=x["basis"],
            )
        )
        if not x["slots"]:
            ratio = x["received"] / x["cost"]
            self.closed[x["leg"]].append(ratio)
            closed.append(
                dict(
                    wallet=self.ix,
                    signal=x["signal"],
                    symbol=x["symbol"],
                    leg=x["leg"],
                    buy=x["buy"],
                    sell=day,
                    age=i - x["start"],
                    cost=x["cost"],
                    value=x["received"],
                    entry=x["entry"],
                    ret=ratio - 1.0,
                    parts=len(set(x["sales"])),
                    first=x["sales"][0],
                    trigger6=x["by_six"],
                    sale6=x["on_six"],
                    timed=x["by_time"],
                    variable=x["dyn"],
                )
            )
            self.x = None
        else:
            assert row[8] > 0
            x["high"] = max(x["high"], row[8])
            why, better = decide(x, t, i, ev[x["start"], 3])
            for piece in x["slots"]:
                if piece["due"] is not None:
                    continue
                reason, lift = (why, better) if why else trim(x, piece["part"], t, i)
                if reason:
                    push = int(
                        not x["leg"] and ev[x["start"], 3] == 100 + i - x["start"]
                    )
                    piece.update(why=reason, better=lift, decision=i, due=i + 1 + push)
                    triggers.append(
                        dict(
                            wallet=self.ix,
                            day=day,
                            signal=x["signal"],
                            buy=x["buy"],
                            symbol=x["symbol"],
                            leg=x["leg"],
                            part=piece["part"],
                            ratio=piece["ratio"],
                            age=i - x["start"],
                            why=reason,
                            improve=int(lift),
                            basis=x["basis"],
                            price=row[8],
                            top=x["high"],
                        )
                    )
        return used, release, delayed

    def evening(self, env, i, rule, other):
        t = env.t
        c = t.code[i]
        if c < 0:
            return 0, 0.0
        base = t.budget[0, rule.arm, i]
        if base <= 0:
            return 0, 0.0
        if self.x:
            return 2, 0.0
        if other.x and other.x["c"] == c:
            return 3, 0.0
        records = self.closed[t.leg[i]][-12:]
        fraction = 0.25 if len(records) == 12 and prod(records) < 1.0 - EPS else 0.5
        size = min(0.625, base * fraction)
        if size < 0.05 - 1.0e-12:
            return 5, 0.0
        return 1, size

    def freeze(self, env, i, r, portion):
        t = env.t
        c = t.code[i]
        assert not self.x and not self.plan
        self.count += 1
        self.plan = dict(
            signal=t.day[i],
            start=i,
            c=c,
            symbol=env.a.names[c],
            leg=t.leg[i],
            amount=self.cash * portion,
            params=r,
            range=amplitude(t, i, c),
        )
        return self.plan["amount"]


def validate(
    env, p, origin=d.b.G, mode="matched", events=None, view=None, *, partial=None
):
    t = env.t
    lo = t.day.searchsorted(origin)
    if view is None:
        view = e.view(t, p, origin, mode, events, tr=env.tr)
    g, _, x, y = view
    if events is None:
        events = e.blank(t)
    if not isinstance(events, tuple):
        events = (events, events)
    start = target(t, lo, at(p, t.day[lo]))
    wallets = (Wallet(0, start), Wallet(1, 1.0 - start))
    before = 1.0
    orders, done, triggers, marks, days, plans = [], [], [], [], [], []
    for i in range(lo, len(t.day)):
        day = t.day[i]
        amounts = []
        off = len(marks)
        for a, event in zip(wallets, events, strict=True):
            amounts.append(
                a.morning(env, i, mode, event, orders, done, triggers, marks, partial)
            )
        used, release, late = map(sum, zip(*amounts, strict=True))
        nav = sum(a.value for a in wallets)
        cash = sum(a.cash for a in wallets)
        delta = nav - before
        assert abs(sum(m["change"] for m in marks[off:]) - delta) < 1.0e-8
        adj = log1p(delta / before) / delta if delta else 1.0 / before
        for m in marks[off:]:
            m["growth"] = m["change"] * adj
        before = nav
        count = len({a.x["symbol"] for a in wallets if a.x})
        policy = at(p, day)
        w = target(t, i, policy)
        rules = (policy.left, policy.right)
        verdict = [
            a.evening(env, i, r, wallets[1 - a.ix])
            for a, r in zip(wallets, rules, strict=True)
        ]
        if not count and any(f > 0 for _, f in verdict):
            wallets[0].cash = w * nav
            wallets[1].cash = (1 - w) * nav
        hold = 0.0
        for a, r, (why, f) in zip(wallets, rules, verdict, strict=True):
            if f:
                hold += a.freeze(env, i, r, f)
            if t.code[i] >= 0:
                plans.append(
                    dict(
                        day=day,
                        wallet=a.ix,
                        symbol=env.a.names[t.code[i]],
                        leg=t.leg[i],
                        verdict=why,
                        portion=f,
                        target=w,
                        capital=a.value / nav,
                        history=len(a.closed[t.leg[i]]),
                    )
                )
        days.append(
            (
                nav,
                cash,
                used,
                release,
                late,
                count,
                hold / nav,
                w,
                *[why for why, _ in verdict],
                *[f for _, f in verdict],
            )
        )
    led = pd.DataFrame(
        days,
        index=g.index,
        columns="nav cash used release delayed held reserved target l r fl fr".split(),
    )
    if partial is not None:
        # 部分成交另建审计账，不以原全成路径约束其后状态。
        return led, pd.DataFrame(orders), pd.DataFrame(marks), pd.DataFrame(done)
    columns = led.columns[:8]
    np.testing.assert_allclose(led[columns], g[columns], atol=1.0e-10, rtol=1.0e-10)
    np.testing.assert_allclose(
        led[["l", "r", "fl", "fr"]],
        np.column_stack([x[:, 15], y[:, 15], x[:, 9], y[:, 9]]),
        atol=1.0e-10,
        rtol=1.0e-10,
    )
    fills = pd.DataFrame(orders)
    clock = pd.DataFrame(triggers)
    if len(fills):
        for j, v in enumerate((x, y)):
            a = fills[fills.wallet == j]
            cols = np.zeros((len(g), 8))
            for req in a.itertuples():
                k = g.index.get_loc(req.day)
                offset = 2 * (req.part + 1)
                cols[k, offset : offset + 2] = [req.quote, req.px]
            np.testing.assert_array_equal(cols, v[:, [34, 35, 31, 25, 32, 26, 33, 27]])
            timers = np.zeros((len(g), 4))
            if len(clock):
                for req in clock[clock.wallet == j].itertuples():
                    k = g.index.get_loc(req.day)
                    timers[k, req.part] = e.WHY.index(req.why)
                    timers[k, 3] += req.improve * (1 << req.part)
            np.testing.assert_array_equal(timers, v[:, [28, 29, 30, 37]])
    path = pd.DataFrame(marks)
    bought = path[path.used > 0]
    parts = pd.DataFrame(done)
    deals = []
    for buy, inputs in bought.groupby("buy"):
        slices = parts[parts.buy == buy] if len(parts) else pd.DataFrame()
        group = path[path.buy == buy]
        complete = len(slices) == len(inputs)
        sell = int(slices.sell.max()) if complete else 0
        cost = inputs.used.sum()
        gain = group.change.sum()
        growth = group.growth.sum()
        assert inputs.symbol.nunique() == 1 and inputs.leg.nunique() == 1
        if complete:
            np.testing.assert_allclose(gain, slices.value.sum() - cost, atol=1.0e-10)
        sells = group[group.release > 0]
        row = inputs.iloc[0]
        deals.append(
            dict(
                signal=row.signal,
                buy=buy,
                symbol=row.symbol,
                leg=row.leg,
                pieces=len(inputs),
                side=2 if len(inputs) == 2 else row.wallet,
                cost=cost,
                growth=growth,
                gain=gain,
                ret=gain / cost,
                sell=sell,
                age=group.age.max(),
                n_sales=sells.day.nunique(),
                fraction=cost / g.nav.shift(fill_value=1.0).loc[buy],
                first=int(sells.day.min()) if len(sells) else 0,
                win=int(gain > EPS * cost) if complete else -1,
            )
        )
    deals = pd.DataFrame(deals)
    closed = deals[deals.sell > 0]
    by = closed.groupby("sell").win.agg(["sum", "size"]).reindex(g.index, fill_value=0)
    np.testing.assert_array_equal(by, g[["won", "sold"]])
    np.testing.assert_allclose(
        [deals.growth.sum(), deals.gain.sum()],
        [log(g.nav.iloc[-1]), g.nav.iloc[-1] - 1],
        atol=1.0e-10,
    )
    np.testing.assert_allclose(
        path.groupby("day").change.sum().reindex(g.index, fill_value=0),
        g.nav - g.nav.shift(fill_value=1),
        atol=1.0e-10,
    )
    return dict(
        deals=deals,
        parts=parts,
        orders=fills,
        triggers=clock,
        marks=path,
        plans=pd.DataFrame(plans),
    )
