"""独立逐仓模拟器。使用 Python 对象、证券日原价与当时现金，独立于批量版的成交流程。
收益归因按实际市值在每一日的增量分摊该日账户对数收益，可加总且不会重复算重叠交易。
"""

from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
from math import log1p, prod

import numpy as np
import pandas as pd

from research.board_v4_20261220.prices import master, name_at

from .engine import DAY_FIELDS, WHY, sim
from .rules import FILTER, SIDE
from .universe import G, R


@lru_cache(1)
def names():
    return master()["names"]


def pick(rule, day):
    if isinstance(rule, dict):
        return rule[max(k for k in rule if k <= day)]
    return rule


def sale(r, leg, second):
    if second and r.secondary:
        offset, leader_days, b, trail, lift, wait = SIDE[r.secondary]
        life = b if leg else leader_days
    else:
        offset = r.br if leg else r.la
        life = r.life_b if leg else r.life_l
        trail = r.trail if leg else 0
        lift, wait = r.lift, r.wait
    return offset + (0 if leg else 50), life, trail, lift, wait


def price(a, day, i, c, q, buy, adjust, mode, fail):
    ref, op, high, low, cl, upper, floor = map(int, q[:7])
    if not 0 < floor < ref < upper < 9999900 or q[7] <= 0:
        return 0, 0, False, -2
    if buy:
        if not q[9]:
            return 0, 0, False, -2
        bid = min((ref * (10000 - adjust) - 1) // 10000, upper - 1)
        if bid < floor:
            return 0, 0, False, -2
    else:
        bid = (
            floor
            if adjust is None
            else min(max(floor, -(-(ref * (10000 + adjust)) // 10000)), upper - 1)
        )
    support = q[12] and (
        day >= R or mode not in ("direct", "directFive", "joint", "strictOpen")
    )
    opening = bool(support and (op < bid if buy else op > bid))
    pen = bid - low if buy else high - bid
    ok = (
        bool(q[9])
        if buy
        else bool(q[10] or (q[11] and op == floor and mode != "floor"))
    )
    ok = (
        ok
        and pen > int(mode == "onecent")
        and not fail
        and low > 0
        and floor <= op <= upper
    )
    asks = {
        "three": 3,
        "five": 5,
        "eight": 8,
        "fiveKnown": 5,
        "directFive": 5,
        "joint": 5,
    }
    count = -1
    if a.raw or mode in asks:
        v = a.raw.get(f"{a.names[c]}_{day}")
        if v is not None:
            count = int((v[:, 3] < bid).sum() if buy else (v[:, 2] > bid).sum())
        if not opening and mode in asks:
            if count >= 0:
                ok = ok and count >= asks[mode]
            elif mode in ("fiveKnown", "joint"):
                ok = False
    if not opening and mode in ("onlyOpen", "strictOpen"):
        ok = False
    if not ok:
        return bid, 0, opening, count
    if not support or mode == "adverse":
        px = high if buy else low
    else:
        px = op + (1 if buy else -1) * int(mode in ("tick", "joint"))
    px = min(bid, high, px) if buy else max(bid, low, px)
    assert (low <= px <= high) and ((buy and px <= bid) or (not buy and px >= bid))
    return bid, px, opening, count


def allow(t, held, i, r, green, c20, c60, due):
    other = all(t.leg[i] != x["leg"] for x in held)
    age = min(i - x["start"] for x in held)
    near = due or any(i - x["start"] + 1 >= x["life"] for x in held)
    weak = bool(t.weak[i])
    k = bool(t.skip[i])
    wasK = any(t.skip[x["start"]] for x in held)
    wasWeak = any(t.weak[x["start"]] for x in held)
    flag = dict(
        all=True,
        other_branch=other,
        gap2=age >= 2,
        gap4=age >= 4,
        green=green,
        due=due,
        low20=c20 < 0.4,
        low60=c60 < 0.4,
        outsideK=not k,
        notWeak=not weak,
        greenOrDue=green or due,
        firstRed=not green,
        near=near,
        nonpos20=c20 <= 0,
        redOrDue=not green or due,
        leader=t.leg[i] == 0,
        breakout=t.leg[i] == 1,
        notDue=not due,
        lessRisk=not k and c20 < 0.4,
        notweakAndGap=not weak and age >= 2,
        kRecover=wasK and not k,
        kOrDue=(wasK or due) and not k,
        weakRecover=wasWeak and not weak,
        weakOrDue=(wasWeak or due) and not weak,
        lateRed=(not green and age >= 3) or due,
        gap3=age >= 3,
        redLow=(not green or due) and c20 < 0.4,
        redLeader=(not green or due) and t.leg[i] == 0,
        redSafe=(not green or due) and not weak,
        redRecover=not green and wasK and not k,
        redBreak=(not green or due) and t.leg[i] == 1,
        nearClean=near and not k,
        redGap2=(not green and age >= 2) or due,
        earlyRed=not green and age <= 3,
        redCurrentK=not green and k,
        dueBreak=due and t.leg[i] == 1,
    )
    return flag[FILTER[r.test]]


def slow(a, rule, start=G, mode="matched", stop=0, shock=None, *, bid_overrides=None):
    t = a.tape
    lo, hi = t.day.searchsorted([start, stop or 20990101])
    history = defaultdict(list)
    prev = peak = cash = 1.0
    live = []
    deals = []
    requests = []
    log = []
    decisions = []
    marks = []
    next_buy = None
    order_n = 0
    for i in range(lo, hi):
        day = int(t.day[i])
        bought = sold = won = delayed = added = trigger = 0
        used = release = 0.0
        retained = []
        changes = []
        assert len({z["c"] for z in live}) == len(live)
        # 独立版先处理卖出，但买单使用原先锁定的金额，买入当天不会进入本循环。
        before = cash
        for x in [*live, *([next_buy] if next_buy else [])]:
            c = x["c"]
            sid = x["start"]
            q = t.bars[i, c]
            buy = x is next_buy
            outgoing = (
                not buy
                and x["due"] is not None
                and i >= x["due"] + int(mode in ("late", "lateAll"))
            )
            bid = px = 0
            opening = False
            delta = 0.0
            prev_value = 0.0 if buy else x["value"]
            if buy or outgoing:
                if buy:
                    assert i == sid + 1 and x["amount"] <= before + 1e-10
                    adj = x["discount"]
                else:
                    assert i > sid + 1
                    adj = (
                        x["lift"] if x["improve"] and i - x["due"] < x["wait"] else None
                    )
                rejected = buy and mode == "lateAll" and order_n % 5 == 0
                if shock is not None:
                    rejected = rejected or shock[i, int(not buy)] in (-1, c + 1)
                bid, px, opening, depth = price(
                    a, day, i, c, q, buy, adj, mode, rejected
                )
                requests.append(
                    dict(
                        signal=x["signal"],
                        day=day,
                        symbol=x["symbol"],
                        leg=x["leg"],
                        add=x["add"],
                        side=int(not buy),
                        quote=bid,
                        px=px,
                        ref=q[0],
                        open=q[1],
                        high=q[2],
                        low=q[3],
                        upper=q[5],
                        floor=q[6],
                        depth=depth,
                        opening=opening,
                        direct=bool(opening and day >= R),
                        minute_ok=depth >= 0,
                        proven=bool(q[12]),
                        age=i - sid,
                        reason=x.get("reason", ""),
                        fail=rejected,
                    )
                )
                if buy:
                    if not px:
                        continue
                    bought = 1
                    added = int(x["add"])
                    used = x["amount"] * px / bid
                    cost = px * q[7] / 100
                    x.update(
                        paid=px,
                        bid=bid,
                        buy=day,
                        used=used,
                        portion=used / prev,
                        cost=cost,
                        units=used / cost,
                        top=cost,
                        value=used,
                        due=None,
                        improve=False,
                        delays=0,
                        log=0.0,
                        dollars=0.0,
                        entry_nav=prev,
                        reason="",
                    )
                    cash -= used
                    assert cash >= -1.0e-10
                elif not px:
                    delayed += 1
                    x["delays"] += 1
            if outgoing and px:
                got = px * q[7] / 100
                stock = got / x["cost"] - 1.0
                delta = x["units"] * got
                cash += delta
                release += delta
                sold += 1
                won += int(stock > 1.0e-11)
                for key in [(x["leg"], None), (x["leg"], x["add"])]:
                    history[key].append(1.0 + stock)
                x.update(
                    sell=day,
                    ask=bid,
                    exit_price=px,
                    stock=stock,
                    account=stock * x["portion"],
                    duration=i - sid,
                )
                deals.append(x)
            else:
                assert q[8] > 0
                delta = x["units"] * q[8]
                x["value"] = delta
                x["top"] = max(x["top"], q[8])
                maturity = i - sid >= x["life"]
                tracked = x["trail"] > 0 and q[8] <= x["top"] * (
                    1 - x["trail"] / 100 + 1e-11
                )
                if x["due"] is None and (maturity or tracked):
                    x.update(
                        due=i + 1,
                        improve=bool(maturity and x["wait"] > 0 and t.calm[i]),
                        reason="expiry" if maturity else "trail",
                        trigger=day,
                    )
                    trigger += 1
                retained.append(x)
            pnl = delta - (x["used"] if buy else prev_value)
            changes.append((x, pnl))
            marks.append(
                dict(
                    day=day,
                    signal=x["signal"],
                    c=c,
                    add=x["add"],
                    symbol=x["symbol"],
                    buy=buy,
                    sell=bool(outgoing and px),
                    px=px,
                    quote=bid,
                    opening=opening,
                    units=x["units"],
                    factor=q[7],
                    start_value=prev_value,
                    end_value=delta,
                    cashflow=(-used if buy else (delta if outgoing and px else 0.0)),
                    pnl=pnl,
                )
            )
        next_buy = None
        live = retained
        value = sum(x["value"] for x in live)
        floating = sum(x["units"] * (t.bars[i, x["c"], 8] - x["cost"]) for x in live)
        nav = cash + value
        ret = nav / prev - 1.0
        assert abs(sum(v for _, v in changes) / prev - ret) < 1.0e-11
        for x, pnl in changes:
            x["log"] += pnl / prev * (log1p(ret) / ret if abs(ret) > 1.0e-14 else 1.0)
            x["dollars"] += pnl
        peak = max(peak, nav)
        dd = 1 - nav / peak
        r = pick(rule, day)
        c = t.code[i]
        extra = bool(any(not x["add"] for x in live) if r.priority else live)
        reach = "no_signal"
        fraction = 0.0
        c20 = c60 = -1.0
        if c >= 0:
            c20 = max([t.corr[0, i, x["c"]] for x in live], default=-1.0)
            c60 = max([t.corr[1, i, x["c"]] for x in live], default=-1.0)
            gate = r.second_gate if extra and r.second_gate >= 0 else r.gate
            weight = t.budget[gate, r.weight, i]
            due = any(x["due"] is not None for x in live)
            leg = int(t.leg[i])
            hist = history[leg, extra if r.priority == 1 else None]
            small = bool(
                r.record
                and len(hist) >= r.record
                and prod(hist[-r.record :]) < 1 - 1.0e-11
            )
            requested = 0.0
            if weight > 0:
                if len(live) >= r.rooms:
                    reach = "full"
                elif c in [x["c"] for x in live]:
                    reach = "same"
                elif extra and not allow(
                    t, live, i, r, floating > 1.0e-11 * nav, c20, c60, due
                ):
                    reach = "filter"
                else:
                    frac = r.base * weight * r.factor
                    if small:
                        frac /= 2
                    if extra:
                        frac *= r.addon * max(0, 1 - r.addon_cut * max(0, c20))
                    if r.gross_guard > 0 and dd >= r.gross_guard:
                        frac /= 2
                    requested = frac
                    amt = min(nav * frac, cash, nav * r.cap - value)
                    if amt <= 0 or amt / nav + 1.0e-12 < r.minsize:
                        reach = "cash"
                    else:
                        reach = "order"
                        order_n += 1
                        fraction = amt / nav
                        discount, life, trail, lift, wait = sale(r, leg, extra)
                        # 合并委托检验只允许用同一信号晚两侧已经确定的折让覆盖买价。
                        if bid_overrides is not None:
                            discount = bid_overrides.get(day, discount)
                        next_buy = dict(
                            signal=day,
                            symbol=a.names[c],
                            c=c,
                            name=name_at(names(), a.names[c], day),
                            start=i,
                            leg=leg,
                            add=extra,
                            occupied=len(live),
                            reserved=fraction,
                            amount=amt,
                            small=small,
                            discount=discount,
                            life=life,
                            trail=trail,
                            lift=lift,
                            wait=wait,
                            prev_pending=due,
                            corr=c20,
                            green=floating > 1.0e-11 * nav,
                        )
                decisions.append(
                    dict(
                        day=day,
                        symbol=a.names[c],
                        leg=leg,
                        add=extra,
                        held=len(live),
                        due=due,
                        floating=floating,
                        why=reach,
                        corr20=c20,
                        corr60=c60,
                        cash=cash,
                        nav=nav,
                        small=small,
                        fraction=fraction,
                        requested=requested,
                    )
                )
        sent = int(reach == "order")
        log.append(
            [
                nav,
                cash,
                dd,
                sold,
                won,
                len(live),
                sent,
                bought,
                delayed,
                fraction,
                used,
                release,
                int(sent and extra),
                added,
                trigger,
                WHY.index(reach),
                value / nav,
                floating,
                c20,
                ret,
            ]
        )
        prev = nav
    f = pd.DataFrame(log, columns=DAY_FIELDS, index=pd.Index(t.day[lo:hi], name="day"))
    assert abs(sum(z["log"] for z in [*deals, *live]) - np.log(prev)) < 1.0e-9
    for x in deals:
        assert abs(x["dollars"] - x["used"] * x["stock"]) < 1.0e-10
        assert x["signal"] < x["buy"] < x["sell"] and x["trigger"] < x["sell"]
        x["due"] = int(t.day[x["due"]])
    return f, dict(
        trades=pd.DataFrame(deals),
        tickets=pd.DataFrame(requests),
        decisions=pd.DataFrame(decisions),
        marks=pd.DataFrame(marks),
        unclosed=pd.DataFrame(live),
    )


def verify(a, r, start=G, mode="matched", stop=0, shock=None):
    x, _ = sim(a.tape, r, start, mode, stop, shock)
    z, detail = slow(a, r, start, mode, stop, shock)
    np.testing.assert_allclose(z, x, rtol=1e-9, atol=1e-10)
    return z, detail, np.abs(x - z).to_numpy().max()
