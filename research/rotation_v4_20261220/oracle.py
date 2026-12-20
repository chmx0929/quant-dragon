"""逐日 Python 账，重新算优先级、买卖价格和每笔现金。独立于并行数值核。

复核交易时点和多仓归并，按实际成交股数登记。每晚一张买入计划、每笔最多两份卖出义务。
"""

from __future__ import annotations

from collections import deque
from math import prod

import numpy as np

from research.multi_v4_20261220 import audit

from . import ledger
from .inputs import DIRECT, FIRST


def minute_price(env, day, i, c, row, buy, adj, mode, fail):
    """独立地从原始分钟行收紧不利估值区间。开盘穿价是用原行情判断的。"""
    regular = "adverse" if mode == "first_only" else "direct"
    plain = audit.price(env, day, i, c, row, buy, adj, regular, fail)
    limit, px = plain[:2]
    if not px or (day >= DIRECT and mode != "first_only"):
        return plain
    if row[1] >= limit if buy else row[1] <= limit:
        return plain
    bars = env.raw.get(f"{env.names[c]}_{day}")
    if bars is None or (mode == "first_equal" and bars[0, 2] != bars[0, 3]):
        return plain
    side = 2 if buy else 3
    minimal = row.copy()
    minimal[side] = bars[0, side]
    checked = audit.price(env, day, i, c, minimal, buy, adj, regular, fail)
    assert checked[0] == limit and checked[1] > 0
    return checked


def clamp(r):
    return min(max(r, -1.0), 1.0)


def funds(data, i, w):
    t = data.t
    k = w.method
    recent = np.any(t.code[max(0, i - w.span) : i] >= 0)
    f = data.factors.iloc[i]
    strength = (f.peer_mix + f["shape"] + f.amount + f.risk_mix) / 4
    trend = f.market_mix
    direction = (
        True,
        recent,
        strength >= 0,
        trend >= 0,
        (f.amount + f.gapmin40 + f.risk_mix) >= 0,
        t.leg[i] == 0,
        recent and strength >= 0,
        recent or trend < 0,
        recent and trend >= 0,
        strength + trend >= 0,
    )
    return (w.a if direction[k] else w.b) / 100.0


def candidate(data, i, p):
    factor = data.t.budget[0, p.arm, i] * p.unit / 100.0
    adj = p.br if data.t.leg[i] else p.lead
    q = 100 * data.feed.q[i, p.quality]
    m = 100 * data.feed.m[i, p.market]
    weak = q + 1e-9 < p.hurdle
    bear = m + 1e-9 < p.surround
    if (weak and p.filter in (1, 3)) or (bear and p.filter in (2, 3)):
        factor = 0.0
    if p.filter == 4 and (weak or bear):
        factor /= 2
    if p.filter == 5:
        adj += 25 if weak else -15
    if p.filter == 6:
        adj += 30 if bear else -10
    if p.filter == 7:
        adj += 40 if q + m < 0 else -20
    return factor, max(adj, 0)


def assess(data, i, x, signal, delta=0):
    t = data.t
    p = x["p"]
    s = x["s"]
    c = x["c"]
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
        )[p.hold]
    )
    q = data.feed.q[i, p.quality] * 100
    m = data.feed.m[i, p.market] * 100
    am = m + 1e-9 >= p.surround
    available = age >= p.start and signal and c != t.code[i]
    replace = False
    if available and p.style in (1, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15):
        replace = q + 1e-9 >= p.hurdle and (
            q - h + m / 2 + 1e-9 >= p.edge
            if p.style == 6
            else am and q - h + 1e-9 >= p.edge
        )
    if p.style == 10:
        replace = available
    early = False
    if p.style in (2, 5):
        early = h <= p.weak + 1e-9
    if p.style == 6:
        early = h + m / 2 <= p.weak + 1e-9
    if p.style == 7:
        early = not am and h <= 1e-9
    early = early and age >= p.start
    carry = False
    if p.style in (3, 4, 5, 7, 11, 12, 13, 14, 15):
        carry = am and h + 1e-9 >= p.strong and (p.style != 7 or not t.skip[i])
    if p.style == 6:
        carry = h + m / 2 + 1e-9 >= p.strong
    normal = max(1, (p.life_b if leg else p.life) + delta)
    active = p.both in (1, 2 * leg)
    calm = bool(t.calm[i] and p.wait > 0)
    extension = active and carry and not replace and normal <= age < normal + p.extra
    allow = p.parallel and active and replace
    if leg and p.trail and price / top <= 1 - p.trail / 100 + 1e-11:
        return 2, 2, calm and age >= normal, allow, False, h
    if active and p.guard and tr and price / entry <= 1 - p.guard * tr / 10000 + 1e-11:
        return 8, 8, False, allow, False, h
    if age >= normal and not extension:
        why = 1 if age == normal else 9
        return why, why, calm, allow, False, h
    if not leg:
        if (
            p.fallback == 1
            and age >= 2
            and tr > 0
            and sum(abs(y / v - 1) for v, y in zip(prev, prev[1:]))
            >= tr / 100.0 - 1e-11
        ):
            return 3, 3, calm, allow, extension, h
        if p.fallback in (2, 3):
            fade = 4 if age >= 5 and price / prev[-4] <= 1 + 1e-11 else 0
            other = 5 if age >= 4 and t.code[i] >= 0 and price / top < 1 - 1e-11 else 0
            return other if p.fallback == 3 else fade, fade, calm, allow, extension, h
    if active and p.style not in (8, 9) and (replace or early):
        reason = 7 if replace else 6
        sell_both = p.share == 100
        if 11 <= p.style <= 15:
            comparison = (-h, q, q - h, m, q + m * 0.5 - h)[p.style - 11]
            cutoff = -p.weak if p.style == 11 else p.weak
            sell_both = sell_both or comparison + 1e-9 >= cutoff
        return (
            reason,
            reason if sell_both else 0,
            calm and p.improve,
            allow,
            extension,
            h,
        )
    return 0, 0, False, allow, extension, h


def policy_at(p, day):
    if isinstance(p, dict):
        return p[max(k for k in p if day >= k)]
    return p


def verify(data, p, raw, start=FIRST, mode="matched", shock=None, end=None):
    """完全重走现金和份额，对照快速核的每个决策日、代号、到期、价格和实际结算。"""
    from . import engine

    stats, y, ba, ll = engine.run(data, p, start, mode, shock, end)
    env = ledger.resource(data.t, data.names, raw)
    t = data.t
    lo = data.lo(start)
    years = policy_at(p, t.day[lo])
    cash = [1.0, 0.0] if years.funds.a == 100 else [0.5, 0.5]
    n = 1 if years.funds.a == 100 else 2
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
        accessible = [0, 0]
        mv = [0.0, 0.0]
        used = released = 0.0
        buys = closes = wins = changes = 0
        # 买单严格从昨晚现金扣款，对侧和当日卖单尚未结算。
        for j in range(n):
            v = pending[j]
            if v is None:
                continue
            s = i - 1
            arm, amount, bp, link = v
            assert amount <= cash[j] + 1e-9
            c = t.code[s]
            z = dict(s=s, c=c, p=arm)
            fail = (
                events[i, 0] in (-1, c + 1)
                or (link and (events[i, 3] == 1 or events[s, 7] == 1))
                or events[i, 10] == j + 1
            )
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
            split = (
                arm.share if arm.share < 100 and arm.both in (1, 2 * branch_id) else 0
            )
            lots = [
                dict(k=k, q=q / 100, due=-1, improve=False, partial=False)
                for k, q in enumerate((split, 100 - split))
                if q > 0
            ]
            pos[j].append(
                dict(
                    **z,
                    link=link,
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
                        fail = (
                            fail
                            or code == 2
                            or (code == 3 and x["link"])
                            or code == 4 + k
                            or (code == 6 and events[i - 1, 7] == 2)
                        )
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
                assert abs(today - row[2]) < 1e-8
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

        # 现金可行性须由全账户的日终状态核对，不能依赖处理证券的顺序。
        def can(j, is_swap):
            arm = arms[j]
            mult, _ = candidate(data, i, arm)
            previous = recent[j][t.leg[i]]
            risk = 0.25 if len(previous) == 12 and prod(previous) < 1 - 1e-11 else 0.50
            equity = cash[j] + mv[j]
            rate = min(0.625, risk * mult)
            if is_swap:
                rate = min(
                    rate * arm.parallel / 100,
                    (0.625 if arm.cap == 625 else arm.cap / 100) - mv[j] / equity,
                )
            return rate + 1e-12 >= 0.05 and cash[j] / equity + 1e-12 >= 0.05

        for j in range(n):
            for x in pos[j]:
                c = x["c"]
                s = x["s"]
                arm = x["p"]
                branch_id = t.leg[s]
                o = ll[offset, 2 * j : 2 * j + 2]
                row = o[o[:, 0] == s + 1][0]
                signal = t.code[i] >= 0 and candidate(data, i, arms[j])[0] > 0
                if signal and arm.feasible:
                    signal = (
                        len(pos[j]) == 1
                        and not any(t.code[i] == w["c"] for z in pos for w in z)
                        and can(j, True)
                    )
                    if (
                        arm.feasible == 2
                        and n == 2
                        and not pos[1 - j]
                        and can(1 - j, False)
                    ):
                        signal = False
                a, b, up, ok, more, h = assess(data, i, x, signal, events[s, 2])
                if (
                    a not in (1, 2, 8, 9)
                    and arm.both in (1, 2 * branch_id)
                    and arm.protect > 0
                    and data.feed.atr[s] > 0
                    and (not arm.cool or data.feed.m[i, arm.market] < 0)
                ):
                    prices = x["history"]
                    top = max(prices)
                    unit = data.feed.atr[s] / 10000
                    if (
                        top / prices[0] >= 1 + arm.protect * unit - 1e-11
                        and prices[-1] / top <= 1 - arm.setback * unit + 1e-11
                    ):
                        if not a:
                            a = 11
                        if not b and arm.liquidate:
                            b = 11
                        if a == 11 and b in (0, 11):
                            up = False
                assert abs(h - row[29]) < 1e-7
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
                if (
                    arm.filter >= 8
                    and signal
                    and not ok
                    and t.code[i] != c
                    and len(pos[j]) == 1
                ):
                    due = [part["due"] for part in x["lots"]]
                    if min(due) >= 0 and min(due) + lag <= i:
                        quality = data.feed.q[i, arm.quality] >= 0
                        market = data.feed.m[i, arm.market] >= 0
                        ordinary = n > 1 and len(pos[1 - j]) == 0 and can(1 - j, False)
                        ok = (
                            True,
                            quality,
                            market,
                            quality and market,
                            quality and not ordinary,
                        )[arm.filter - 8]
                if ok and (arm.style == 8 or any(a["due"] >= 0 for a in x["lots"])):
                    accessible[j] = s + 1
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
                    if len(pos[j]) > 1 or not accessible[j] or not arm.parallel:
                        continue
                    size = min(
                        size * arm.parallel / 100,
                        (0.625 if arm.cap == 625 else arm.cap / 100)
                        - mv[j] / (cash[j] + mv[j]),
                    )
                    discount = max(0, discount + arm.bid_adj)
                size = min(size, cash[j] / (cash[j] + mv[j]))
                if size + 1e-12 >= 0.05:
                    offers[j] = (arm, size, discount, accessible[j])
            if any(offers) and not any(pos):
                a = funds(data, i, plan.funds)
                cash = [total * a, total * (1 - a)]
            for j in range(n):
                if offers[j] is not None:
                    arm, rate, discount, link = offers[j]
                    pending[j] = (arm, (cash[j] + mv[j]) * rate, discount, link)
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
