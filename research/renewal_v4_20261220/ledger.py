"""逐张保留实际现金账、成交、触发和可支配预算。成交证据与前一轮逐张对齐。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.exit_v4_20261220 import design as d
from research.multi_v4_20261220 import audit as prev
from research.rotation_v4_20261220.ledger import (
    annual as annual,
)
from research.rotation_v4_20261220.ledger import (
    intraday as intraday,
)
from research.rotation_v4_20261220.ledger import (
    record,
    resource,
    trades,
    validate,
)

from . import account as e
from . import rules as r
from .decisions import WHY
from .inputs import DIRECT, FIRST


def details(
    data, policy, raw, start=FIRST, mode="matched", shock=None, end=None, verify=True
):
    """用另一份按原始分钟数计价的实现逐张核对，生成审计用的分批台账。"""
    stat, y, banks, lots = e.run(data, policy, start, mode, shock, end)
    g = record(y)
    deals = trades(data, g, lots)
    if verify:
        validate(data, stat, g, banks, lots, deals)
    t = data.t
    lo = data.lo(start)
    verify_prices = shock is None and mode in (
        "matched",
        "joint",
        "joint_late",
        "late",
        "five",
        "direct",
        "adverse",
        "tick",
        "floor",
        "directFive",
        "first_minute",
        "first_equal",
        "first_only",
    )
    env = resource(t, data.names, raw)
    regular = "joint" if mode == "joint_late" else mode
    marks = []
    decisions = []
    sales = []
    plans = []
    orders = []
    due = {}
    matrix, index = r.book(t, policy)
    pack, _ = e.split(matrix)
    lag = e.mode_arg(mode)[1]
    previous = g.nav.shift(fill_value=1.0).to_numpy()

    def stamp(i):
        return t.day[i] if 0 <= i < len(t.day) else 0

    def ticket(
        day, j, s, isbuy, part, qty, bp, limit, px, why, decided, first, code, slot
    ):
        i = data.lo(day)
        row = t.bars[i, code]
        symbol = data.names[code]
        buy = bool(isbuy)
        adj = None if bp < 0 else int(bp)
        fail = False
        opening = False
        depth = -1
        if verify_prices:
            pricing = prev.price
            if regular.startswith("first_"):
                from research.rotation_v4_20261220.oracle import minute_price

                pricing = minute_price
            quote, actual, opening, depth = pricing(
                env, day, i, code, row, buy, adj, regular, fail
            )
            assert quote == limit and actual == px, (
                day,
                symbol,
                j,
                mode,
                quote,
                limit,
                actual,
                px,
            )
        if px:
            assert row[3] <= px <= row[2] and (
                row[3] < limit if buy else row[2] > limit
            )
            assert (
                (px <= limit and i == s + 1)
                if buy
                else (px >= limit and i > s + 1 and day > decided)
            )
            assert not (buy and row[14])
            assert not (not buy and row[2] == row[6])
        orders.append(
            dict(
                day=day,
                wallet=j,
                signal=t.day[s],
                symbol=symbol,
                leg=t.leg[s],
                action="buy" if buy else "sell",
                part=part,
                ratio=qty,
                age=i - s,
                decided=decided,
                due=first,
                why=why,
                bp=bp,
                quote=limit,
                px=px,
                ref=row[0],
                open=row[1],
                high=row[2],
                low=row[3],
                close=row[4],
                upper=row[5],
                floor=row[6],
                allowed=row[9] if buy else row[10],
                executable=row[11],
                st=row[14],
                depth=depth,
                opening=opening and px > 0,
                direct=opening and day >= DIRECT and px > 0,
                support=bool(row[12]),
                slot=slot,
            )
        )

    for k in np.flatnonzero(t.code[lo : lo + len(g)] >= 0):
        i = lo + k
        for j in range(2):
            a = banks[k, j]
            p = pack[index[i], j]
            # 即使当晚不持仓，也保存被额外过滤的首名。
            plans.append(
                dict(
                    day=t.day[i],
                    wallet=j,
                    arm=d.ARMS[p[0]],
                    symbol=data.names[t.code[i]],
                    leg=t.leg[i],
                    cash=a[0],
                    value=a[1],
                    freeze=a[2],
                    bp=int(a[3]),
                    why=e.VERDICT[int(a[4])],
                    source=stamp(int(a[5]) - 1),
                    base=a[6],
                    cap=a[7],
                    q=a[8],
                    m=a[9],
                    history=a[10],
                    held=int(a[11]),
                    closed_l=int(a[12]),
                    closed_b=int(a[13]),
                    reset=int(g.iloc[k]["reset"]),
                    left=g.iloc[k].left_w,
                )
            )
    for k, slot in zip(*np.nonzero(lots[:, :, 0]), strict=True):
        i = lo + k
        day = t.day[i]
        x = lots[k, slot]
        j = int(slot // 2)
        s = int(x[0]) - 1
        leg = int(t.leg[s])
        code = int(t.code[s])
        rec = dict(
            wallet=j,
            signal=t.day[s],
            symbol=data.names[code],
            leg=leg,
            buy=stamp(s + 1),
        )
        rule = pack[index[s], j]
        if x[7]:
            assert x[35] == 0
            why = "entry"
            ticket(
                day,
                j,
                s,
                True,
                -1,
                1.0,
                int(banks[k - 1, j, 3]),
                x[9],
                x[8],
                why,
                t.day[s],
                day,
                code,
                slot,
            )
        if x[4] == 0:
            continue
        remain = x[10] + x[11]
        changed = bool(x[1])
        prior = 0.0 if changed else float(lots[k - 1, slot, 3])
        assert changed or int(lots[k - 1, slot, 0]) == s + 1
        marks.append(
            dict(
                **rec,
                day=day,
                used=x[1],
                release=x[2],
                value=x[3],
                quantity=x[4],
                basis=x[5],
                remaining=remain,
                carried=prior,
                high=x[6],
                age=i - s,
                cost=x[26],
                change=x[27],
                growth=x[28],
                swap_source=stamp(int(x[35]) - 1),
                slot=slot,
            )
        )
        if remain > 0:
            decisions.append(
                dict(
                    **rec,
                    day=day,
                    age=i - s,
                    cost=x[5],
                    share=remain,
                    high=x[6],
                    price=t.bars[i, code, 8],
                    strength=x[29],
                    limit_nights=int(x[30]),
                    market=x[31],
                    extended=int(x[32]),
                    parallel_ok=int(x[33]),
                    pending=int(x[34]),
                    candidate=data.names[t.code[i]] if t.code[i] >= 0 else "",
                    why0=WHY[int(x[18])],
                    why1=WHY[int(x[19])],
                )
            )
        for z in range(2):
            cause = int(x[18 + z])
            earliest = int(x[20 + z]) - 1
            key = (j, s, z)
            if cause:
                assert key not in due and earliest > i
                due[key] = (day, WHY[cause])
                original = x[26] / previous[s - lo + 1]
                sales.append(
                    dict(
                        **rec,
                        day=day,
                        part=z,
                        age=i - s,
                        fraction=x[10 + z],
                        entry_weight=original,
                        why=WHY[cause],
                        lift=x[22 + z],
                        due=stamp(earliest),
                    )
                )
            if (
                earliest >= 0
                and i >= earliest + lag
                and (x[10 + z] > 0 or x[12 + z] > 0)
            ):
                bp = int(rule[6]) if x[22 + z] and i - earliest < rule[7] else -1
                trig, why = due[key]
                ticket(
                    day,
                    j,
                    s,
                    False,
                    z,
                    x[12 + z] or x[10 + z],
                    bp,
                    x[14 + z],
                    x[16 + z],
                    why,
                    trig,
                    stamp(earliest),
                    code,
                    slot,
                )
    result = dict(
        deals=deals,
        nav=g.reset_index(),
        marks=pd.DataFrame(marks),
        orders=pd.DataFrame(orders),
        triggers=pd.DataFrame(sales),
        states=pd.DataFrame(decisions),
        plans=pd.DataFrame(plans),
    )
    if verify:
        z = result["orders"]
        assert len(z.query("action=='buy' and px>0")) == g.buys.sum()
        assert len(z.query("action=='sell'")) == y["orders"].sum()
        z = result["marks"]
        assert z[z.used > 0].groupby(["wallet", "signal"]).size().eq(1).all()
        assert (
            z[z.value > 0]
            .groupby("day")
            .signal.nunique()
            .reindex(g.index, fill_value=0)
            == g.held
        ).all()
        assert len(z[z.remaining == 0]) == len(z[z.used > 0]) - g.wallet_held.iloc[-1]
        assert len(result["plans"].query("why=='together'")) == g.swap_orders.sum()
        assert (
            result["plans"].groupby("day").freeze.sum().reindex(g.index, fill_value=0)
            - g.locked
        ).abs().max() < 1e-9
        assert (g.swap_orders == 0).all() and (g.swap_buys == 0).all()
        assert np.max(banks[:, :, 11]) <= 1 and not np.any(lots[:, 1::2, :])
        assert not ((result["plans"].freeze > 0) & (result["plans"].held > 0)).any()
    return stat, g, result
