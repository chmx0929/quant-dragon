"""逐日 Python 账，重新算优先级、买卖价格和每笔现金。独立于并行数值核。

复核交易时点和多仓归并，按实际成交股数登记。每晚一张买入计划、每笔最多两份卖出义务。
"""

from __future__ import annotations

from collections import deque
from math import prod

import numpy as np

from research.multi_v4_20261220 import audit
from research.rotation_v4_20261220 import ledger
from research.rotation_v4_20261220.oracle import clamp, minute_price

from .decisions import prepare
from .inputs import FIRST


def funds(data, i, w):
    t = data.t

    def flag(n):
        return int(any(t.code[max(0, i - n) : i] >= 0))

    if w.span <= 20:
        active = flag(w.span)
    elif w.span == 21:
        active = sum(flag(n) for n in [5, 10, 20]) / 3
    else:
        active = sum(flag(n) for n in range(1, 21)) / 20.0
    mood = data.feed.m[i, w.market] * 100 - w.base
    if w.method in (7, 8):
        mood = (mood + (100 if w.method == 7 else -100) * data.feed.q[i, 3]) / 2
    liquid = (0.5 + mood / (2 * w.width)) if w.width else int(mood >= -1.0e-9)
    b = min(1, max(0, liquid))
    x = 1 - 2 * active * b
    skew = (
        x,
        1 - 2 * b,
        1 - 2 * active,
        1 - active - b,
        active * (1 - 2 * b),
        1 - 2 * active * (1 - b),
        1 - 2 * (1 - active) * b,
        x,
        x,
        1 - 2 * (b if t.leg[i] else active),
    )[w.method]
    return min(95, max(5, round(round(float(w.center + w.power * skew), 9)))) / 100.0


def candidate(data, i, p):
    t = data.t
    x = data.feed
    conditions = [
        False,
        x.m[i, 1] < 0,
        x.m[i, 5] < 0,
        x.q[i, 3] < 0,
        x.q[i, 7] < 0,
        any(t.code[max(0, i - 10) : i] >= 0),
        not t.calm[i],
        x.atr[i] >= 4,
    ]
    discount = p.br if t.leg[i] else p.lead
    add = p.price if conditions[p.valid] else 0
    return t.budget[0, p.arm, i] * p.mult / 100, max(0, discount + add)


def permission(x, p, leg, period, h, m):
    limit = p.alt if leg and p.alt >= 0 else p.extra
    if not p.style or p.scope not in (2, leg) or not limit:
        return 1
    if period >= limit:
        return 9
    a = h - p.h
    b = m - p.m

    def passmark(value):
        return value >= -1.0e-9

    if p.style in (3, 7, 9):
        if period == 0:
            # 按次列举当晚能获准的晚数，后面不再重新计算初始额度。
            grant = 0
            for j in range(limit):
                if passmark(a - max(p.step, 1) * j) and passmark(
                    b - (0 if p.style == 3 else j * max(1, p.step))
                ):
                    grant += 1
            x["grant"] = grant
        if period >= x["grant"]:
            return 12 if period else 7 if passmark(b) else 6
        if p.style == 3:
            return 0
        if p.style == 9:
            return 0 if passmark(b) else 6
    if p.style == 4:
        if not passmark(b + 30):
            return 6
        return 0 if passmark(a + 0.5 * b - period * p.step) else 13
    delta = period * p.step
    market_step = {5: delta, 6: delta / 2}.get(p.style, 0)
    alpha_step = {2: delta, 6: delta, 8: -p.step if period else 0}.get(p.style, 0)
    if not passmark(b - market_step):
        return 6
    return 0 if passmark(a - alpha_step) else 7


def assess(data, i, x, delta=0):
    t = data.t
    p = x["p"]
    s = x["s"]
    leg = t.leg[s]
    age = i - s
    prev = x["history"]
    entry = prev[0]
    top = max(prev)
    price = prev[-1]
    tr = data.feed.atr[s]
    unit = max(tr, 1.0) / 100.0
    k = min(3, age)
    z = price / prev[-k - 1] - 1.0
    index = data.macro.sse
    excess = z - (index.iat[i] / index.iat[i - k] - 1)
    last = clamp((price / prev[-2] - 1) / unit)
    large = clamp((price / entry - 1) / unit)
    decline = clamp(1 + 2 * (price / top - 1) / unit)
    trend = clamp(z / unit)
    alpha = clamp(excess / unit)
    moves = np.diff(prev[-(k + 1) :])
    moves[abs(moves) <= 1e-11 * np.array(prev[-k - 1 : -1])] = 0
    direction = moves.sum() / max(1.0e-12, np.abs(moves).sum())
    breadth = np.sign(moves).mean()
    h = (
        100
        * (
            0,
            last,
            large,
            decline,
            alpha,
            (large + decline + last + alpha) / 4,
            (large + trend + alpha) / 3,
            (last + decline) / 2,
            (trend + decline) / 2,
            (alpha + decline + large) / 3,
            (direction + decline) / 2,
            (breadth + decline + alpha) / 3,
            (direction + breadth + large + decline) / 4,
        )[p.hold]
    )
    m = data.feed.m[i, p.market] * 100
    normal = max(1, (p.life_b if leg else p.life) + delta)
    tilt = bool(p.lift and p.wait and t.calm[i])
    if leg and p.trail and price / top <= 1 - p.trail * 0.01 + 1.0e-11:
        return 2, 2, tilt and age >= normal, False, h
    if p.stop and tr > 0 and price / entry <= 1 - p.stop * tr / 10000.0 + 1.0e-11:
        return 8, 8, False, False, h
    if age >= normal:
        stop = permission(x, p, leg, age - normal, h, m)
        if stop:
            return stop, stop, tilt, False, h
    if (
        p.protect
        and tr > 0
        and m < p.cold - 1e-9
        and top / entry >= 1 + p.protect * tr / 10000.0 - 1.0e-11
        and price / top <= 1 - p.fall * tr / 10000.0 + 1.0e-11
    ):
        return 11, 11, False, False, h
    a = b = 0
    if not leg and p.share:
        red = price / top < 1 - 1e-11
        criteria = (
            red and t.code[i] >= 0,
            red,
            price / prev[-2] < 1 - 1e-11,
            True,
            red and m < -1e-9,
            tr > 0 and price / top <= 1 - tr / 200 + 1.0e-11,
        )
        if age >= normal:
            a = 10
        elif age >= p.first and criteria[p.method - 1]:
            a = 5
        if p.second <= age < normal and price / prev[-p.back - 1] <= 1 + 1.0e-11:
            b = 4
    return a, b, tilt, age >= normal, h


def policy_at(p, day):
    if isinstance(p, dict):
        return p[max(k for k in p if day >= k)]
    return p


def verify(data, p, raw, start=FIRST, mode="matched", shock=None, end=None):
    """完全重走现金和份额，对照快速核的每个决策日、代号、到期、价格和实际结算。"""
    from . import account as engine

    data = prepare(data)

    stats, y, ba, ll = engine.run(data, p, start, mode, shock, end)
    env = ledger.resource(data.t, data.names, raw)
    t = data.t
    lo = data.lo(start)
    cash = [0.5, 0.5]
    n = 2
    pos = [[], []]
    pending = [None, None]
    recent = [[deque(maxlen=12), deque(maxlen=12)] for k in range(2)]
    prior = peak = 1.0
    count = win = 0
    state = {}
    checks = actions = 0
    rows = []
    oracle = []
    events = engine.faults(t) if shock is None else shock
    lag = 1 if mode in ("late", "joint_late") else 0
    call = "joint" if mode == "joint_late" else mode

    def quote(i, x, buy, adj, fail):
        pricing = minute_price if mode.startswith("first_") else audit.price
        return pricing(
            env, t.day[i], i, x["c"], t.bars[i, x["c"]], buy, adj, call, fail
        )[:2]

    for offset in range(len(y)):
        i = lo + offset
        day = t.day[i]
        plan = policy_at(p, day)
        arms = [plan.left, plan.right]
        mv = [0.0, 0.0]
        used = released = 0.0
        buys = closes = wins = changes = 0
        # 买单严格从昨晚现金扣款，对侧和当日卖单尚未结算。
        for j in range(n):
            v = pending[j]
            if v is None:
                continue
            s = i - 1
            arm, amount, bp = v
            assert not pos[j]
            assert amount <= cash[j] + 1e-9
            c = t.code[s]
            z = dict(s=s, c=c, p=arm)
            fail = events[i, 0] in (-1, c + 1) or events[i, 10] == j + 1
            limit, price = quote(i, z, True, bp, fail)
            block = ll[offset, 2 * j : 2 * j + 2]
            ticket = block[block[:, 7] == 1.0]
            assert (
                len(ticket) == 1
                and ticket[0, 8] == price
                and ticket[0, 9] == limit
                and ticket[0, 0] == s + 1
            )
            pending[j] = None
            checks += 1
            if not price:
                continue
            branch_id = t.leg[s]
            bought = (
                amount * (events[i, 4] / 100 if events[i, 4] > 0 else 1) * price / limit
            )
            basis = price * t.bars[i, c, 7] / 100.0
            used += bought
            cash[j] -= bought
            buys += 1
            split = arm.share if not branch_id else 0
            lots = [
                dict(k=k, q=q / 100, due=-1, improve=False, partial=False)
                for k, q in enumerate((split, 100 - split))
                if q > 0
            ]
            pos[j].append(
                dict(
                    **z,
                    grant=0,
                    units=bought / basis,
                    amount=bought,
                    lots=lots,
                    proceeds=0.0,
                    history=[basis],
                )
            )
            if s not in state:
                state[s] = [0.0, 0.0, 0]
            state[s][0] += bought
            state[s][2] += 1
        for j in range(n):
            for x in pos[j].copy():
                c = x["c"]
                s = x["s"]
                arm = x["p"]
                branch_id = t.leg[s]
                o = ll[offset, 2 * j : 2 * j + 2]
                one = o[o[:, 0] == s + 1]
                assert len(one) == 1
                row = one[0]
                today = 0.0
                for part in x["lots"].copy():
                    due = part["due"]
                    k = part["k"]
                    if due < 0 or i < due + lag:
                        continue
                    assert i > s + 1
                    adj = arm.lift if part["improve"] and i - due < arm.wait else None
                    fail = events[i, 1] in (-1, c + 1) or events[s, 8] == i + 1
                    if i == due + lag:
                        code = events[i, 3]
                        fail = fail or code == 2 or code == 4 + k
                    limit, price = quote(i, x, False, adj, fail)
                    assert row[14 + k] == limit and row[16 + k] == price
                    checks += 1
                    if not price:
                        continue
                    q = part["q"]
                    if events[i, 5] and not part["partial"]:
                        q *= events[i, 5] / 100
                        part["partial"] = True
                        part["q"] -= q
                    else:
                        x["lots"].remove(part)
                    today += q * x["units"] * price * t.bars[i, c, 7] / 100
                    assert abs(q - row[12 + k]) < 1e-11
                assert abs(today - row[2]) < 1e-8, (day, j, today, row[2], x)
                x["proceeds"] += today
                cash[j] += today
                released += today
                state[s][1] += today
                if not x["lots"]:
                    state[s][2] -= 1
                    if state[s][2] == 0:
                        closes += 1
                        wins += int(state[s][1] / state[s][0] > 1 + 1e-11)
                    recent[j][branch_id].append(x["proceeds"] / x["amount"])
                    pos[j].remove(x)
                    continue
                z = t.bars[i, c, 8]
                x["history"].append(z)
                mv[j] += x["units"] * sum(a["q"] for a in x["lots"]) * z
        for j in range(n):
            for x in pos[j]:
                c = x["c"]
                s = x["s"]
                arm = x["p"]
                branch_id = t.leg[s]
                o = ll[offset, 2 * j : 2 * j + 2]
                row = o[o[:, 0] == s + 1][0]
                a, b, up, more, h = assess(data, i, x, events[s, 2])
                assert (
                    row[30] == x["grant"]
                    and abs(data.feed.m[i, arm.market] * 100 - row[31]) < 1.0e-7
                )
                assert abs(h - row[29]) < 1e-7, (
                    day,
                    j,
                    x["history"],
                    h,
                    row[29],
                    arm.hold,
                )
                for part in x["lots"]:
                    k = part["k"]
                    reason = (a if k == 0 else b) if part["due"] < 0 else 0
                    assert row[18 + k] == reason, (day, j, k, reason, row[18 + k], arm)
                    if reason:
                        actions += 1
                        part["due"] = i + 1 + int(events[s, 9] == i - s)
                        part["improve"] = bool(up)
                    assert (
                        row[20 + k] == part["due"] + 1
                        and bool(row[22 + k]) == part["improve"]
                    )
                keep = any(part["due"] < 0 for part in x["lots"])
                assert bool(row[32]) == bool(keep and more)
                changes += int(bool(keep and more))
        count += closes
        win += wins
        total = sum(cash) + sum(mv)
        peak = max(peak, total)
        assert used <= prior + 1e-9
        if t.code[i] >= 0 and not any(
            t.code[i] == x["c"] for book in pos for x in book
        ):
            offers = [None, None]
            for j in range(n):
                arm = arms[j]
                mult, discount = candidate(data, i, arm)
                previous = recent[j][t.leg[i]]
                risk = (
                    0.25 if len(previous) == 12 and prod(previous) < 1 - 1e-11 else 0.50
                )
                size = min(0.625, risk * mult)
                if pos[j]:
                    continue
                size = min(size, cash[j] / (cash[j] + mv[j]))
                if size + 1e-12 >= 0.05:
                    offers[j] = (arm, size, discount)
            if any(offers) and not any(pos):
                a = funds(data, i, plan.funds)
                cash = [total * a, total * (1 - a)]
            for j in range(n):
                if offers[j] is not None:
                    arm, rate, discount = offers[j]
                    pending[j] = (arm, cash[j] * rate, discount)
                    assert int(ba[offset, j, 3]) == discount
        d = [a[1] if a else 0.0 for a in pending]
        rows.append(
            (
                total,
                sum(cash),
                1 - total / peak,
                closes,
                wins,
                sum(map(len, pos)),
                sum(bool(a) for a in pending),
                buys,
                used,
                released,
                sum(mv) / total,
                sum(d),
                changes,
            )
        )
        assert (
            np.max(abs(ba[offset, :, 0] - cash)) < 1e-8
            and np.max(abs(ba[offset, :, 2] - d)) < 1e-8
        ), (day, cash, ba[offset], d, plan)
        oracle.append([*cash, *mv, *d])
        prior = total
    expected = y[
        [
            "nav",
            "cash",
            "dd",
            "n",
            "win",
            "held",
            "plan",
            "buys",
            "used",
            "release",
            "gross",
            "reserved",
            "extensions",
        ]
    ].to_numpy()
    np.testing.assert_allclose(rows, expected, rtol=1e-9, atol=1e-9)
    np.testing.assert_allclose(
        oracle, np.hstack([ba[:, :, j] for j in range(3)]), atol=1e-9, rtol=1e-9
    )
    assert count == stats.n and abs(win / max(count, 1) - stats.win) < 1e-11
    return dict(
        days=len(rows),
        orders=checks,
        triggers=actions,
        closed=count,
        wins=win,
        delta=np.max(np.abs(expected - rows)),
    )
