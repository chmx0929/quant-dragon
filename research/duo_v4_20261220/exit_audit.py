"""从手工可追溯的指令、复权价、持有天数独立复核退出。没有预先计算任何一笔的卖出日。"""

from __future__ import annotations

from collections import deque
from math import prod
from types import SimpleNamespace

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import audit, blend

from . import basis as b
from . import exit_book as eb
from . import traces


def triggered(t, i, v):
    day = i - v["i"]
    c = v["c"]
    m = v["life"]
    last = t.bars[i, c, 8]
    if v["leg"]:
        return day >= m, (
            v["trail"] > 0 and last <= v["peak"] * (1 - v["trail"] / 100 + 1e-11)
        )
    kind = v["method"]
    if kind == "fixed":
        return day >= m, False
    if day < m - 1 or day >= m + 1:
        return day > m, False
    p = last / v["peak"]
    down = last / t.bars[i - 1, c, 8] <= 1 + 1.0e-11
    loss = last / v["basis"] < 1 - 1.0e-11
    retreat = p <= 0.98 + 1e-11
    start = v["i"]
    before = t.bars[max(0, start - 9) : start + 1, c]
    ok = len(before) == 10 and (before[:, :5] > 0).all()
    amp = np.mean([(hi - lo) / ref for ref, op, hi, lo in before[:, :4]]) if ok else 1.0
    state = {
        "red": down,
        "loss": loss,
        "pull2": retreat,
        "pull4": p <= 0.96 + 1e-11,
        "uncalm": not t.calm[i],
        "weakK": t.skip[i],
        "two_down": last / t.bars[i - 2, c, 8] < 1 - 1.0e-11,
        "vote": sum((down, loss, retreat)) >= 2,
        "amplitude": p <= 1.0 - amp + 1.0e-11,
        "wait_green": day == m and down,
        "early_red": day == m or down,
    }
    return bool(state[kind]), False


def replay(a, book, ids, origin, mode, event):
    t = a.tape
    s = t.day.searchsorted(origin)
    cash = prev = high = 1.0
    logs = []
    settled = []
    requests = []
    instructions = []
    marks = []
    performance = [deque(maxlen=12), deque(maxlen=12)]
    order = lot = None
    for i in range(s, len(t.day)):
        now = t.day[i]
        amount = sale = current = 0.0
        bought = sold = won = delay = trigger = 0
        if order or lot:
            assert not (order and lot)
            buy = bool(order)
            v = order if order else lot
            c = v["c"]
            bar = t.bars[i, c]
            old = 0.0 if buy else v["value"]
            sent = buy or (
                v["due"] and i >= v["due"] + int(mode in ("late", "lateAll"))
            )
            px = price = 0
            opening = False
            if sent:
                assert (i - v["i"] == 1) == buy
                bp = (
                    v["discount"]
                    if buy
                    else v["lift"]
                    if v["calm"] and i - v["due"] < v["wait"]
                    else None
                )
                failed = event[i, int(not buy)] in (-1, c + 1) or (
                    buy and mode == "lateAll" and len(instructions) % 5 == 0
                )
                price, px, opening, depth = audit.price(
                    a, now, i, c, bar, buy, bp, mode, failed
                )
                requests.append(
                    dict(
                        day=now,
                        signal=v["signal"],
                        symbol=v["symbol"],
                        side=int(not buy),
                        quote=price,
                        px=px,
                        opening=opening,
                        direct=bool(opening and now >= b.R),
                        minute_ok=depth >= 0,
                        depth=depth,
                        age=i - v["i"],
                        low=bar[3],
                        high=bar[2],
                        failed=failed,
                    )
                )
            if buy:
                order = None
                if px:
                    amount = v["amount"] * px / price
                    assert amount <= cash + 1.0e-10
                    cash -= amount
                    bought = 1
                    cost = px * bar[7] / 100.0
                    v.update(
                        buy=now,
                        used=amount,
                        basis=cost,
                        units=amount / cost,
                        peak=cost,
                        paid=px,
                        bid=price,
                        due=0,
                        trigger=0,
                        delays=0,
                        calm=False,
                    )
                    lot = v
            elif sent:
                if px:
                    sale = px * bar[7] / 100.0 * v["units"]
                    ratio = sale / v["used"]
                    performance[v["leg"]].append(ratio)
                    cash += sale
                    sold = 1
                    won = int(ratio > 1.0 + 1.0e-11)
                    v.update(sell=now, ask=price, exit_price=px, stock=ratio - 1)
                    assert (
                        v["signal"] < v["buy"] < v["sell"] and v["trigger"] < v["sell"]
                    )
                    settled.append(v)
                    lot = None
                else:
                    v["delays"] += 1
                    delay = 1
            if lot:
                current = v["units"] * bar[8]
                v.update(peak=max(v["peak"], bar[8]), value=current)
                if not v["due"]:
                    mature, trailing = triggered(t, i, v)
                    if mature or trailing:
                        trigger = 1
                        v.update(
                            due=i + 1,
                            trigger=now,
                            calm=bool(mature and t.calm[i] and v["wait"]),
                        )
            if lot or sold:
                marks.append(
                    dict(
                        day=now,
                        signal=v["signal"],
                        symbol=v["symbol"],
                        c=c,
                        px=px,
                        quote=price,
                        opening=opening,
                        buy=bool(bought),
                        sell=bool(sold),
                        start_value=old,
                        end_value=current,
                        units=v["units"],
                        cashflow=sale - amount,
                        pnl=current - old + sale - amount,
                    )
                )
        nav = cash + current
        high = max(nav, high)
        fraction = 0.0
        if not lot and t.code[i] >= 0:
            r = book[ids[i]]
            leg = t.leg[i]
            equity = t.budget[int(r[7]), int(r[8]), i]
            hist = performance[leg]
            half = len(hist) == 12 and prod(hist) < 1.0 - 1.0e-11
            p = min(r[11], equity * r[10] * (0.5 if half else 1.0))
            if p >= r[15] - 1e-12:
                fraction = p
                c = t.code[i]
                symbol = a.names[c]
                v = dict(
                    i=i,
                    signal=now,
                    c=c,
                    symbol=symbol,
                    name=audit.name_at(audit.names(), symbol, now),
                    leg=leg,
                    add=False,
                    fraction=p,
                    amount=p * nav,
                    discount=int(r[leg]) + (0 if leg else 50),
                    life=int(r[leg + 2]),
                    trail=int(r[4]) if leg else 0,
                    lift=int(r[5]),
                    wait=int(r[6]),
                    method=eb.SIGNALS[int(r[22])],
                    reduced=half,
                )
                instructions.append(v.copy())
                order = v
        logs.append(
            [
                nav,
                cash,
                1 - nav / high,
                sold,
                won,
                int(lot is not None),
                int(order is not None),
                bought,
                delay,
                fraction,
                amount,
                sale,
                trigger,
                current / nav,
                nav / prev - 1,
            ]
        )
        prev = nav
    g = pd.DataFrame(
        logs,
        index=pd.Index(t.day[s:], name="day"),
        columns="nav cash dd sold won held orders bought delayed fraction used release trigger gross ret".split(),
    )
    data = dict(
        trades=pd.DataFrame(settled),
        unclosed=pd.DataFrame([lot] if lot else []),
        marks=pd.DataFrame(marks),
        tickets=pd.DataFrame(requests),
        decisions=pd.DataFrame(instructions),
    )
    return blend.pack(a, g, data), data


def check(a, book, series, tr, origin, mode, event=None):
    t = a.tape
    if event is None:
        event = np.zeros((len(t.day), 2), np.int8)
    path, result, x, y = eb.view(t, book, series, tr, origin, mode, event)
    indices = eb.parameters(t, series)
    records = []
    details = []
    diff = []
    for side, expected in enumerate((x, y)):
        u, v = replay(a, book, indices[side], origin, mode, event)
        calculated = expected[:, list(range(12)) + [14, 16, 19]]
        np.testing.assert_allclose(u.path, calculated, atol=1.0e-9, rtol=1.0e-9)
        diff.append(np.max(np.abs(u.path.to_numpy() - calculated)))
        records.append(u)
        details.append(v)
    e = traces.Evidence(records, details, max(diff), 0)
    p = SimpleNamespace(
        share={d: z[2] for d, z in series.items()}, policy="fixed", reset=True
    )
    bundle = traces.merge(e, path, p)
    return path, e, bundle
