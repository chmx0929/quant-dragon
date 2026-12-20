"""把模型决策、订单、实际回款、持仓贡献分开。检查资产守恒和两侧归并，胜率按完整平仓统计。"""

from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace

import numpy as np
import pandas as pd

from research.exit_v4_20261220 import suite as old
from research.multi_v4_20261220 import audit as prev
from research.multi_v4_20261220 import execution, metrics

from . import engine as e
from . import rules as r
from .decisions import WHY
from .inputs import DIRECT, FIRST

OLD_NAMES = {
    "v4": "v4",
    "K15W": "K15W",
    "KK4": "Four_H_Kpair",
    "GK4": "Four_H_G50",
    "Q": "Q_KK_even",
    "J": "J_KK_part50",
}


def record(g):
    # 两侧同一天只会打开同一首名。持有笔数按不同买日区分，跨日不加仓。
    x = g.copy()
    x["sold"] = x.n.astype(int)
    x["won"] = x.win.astype(int)
    x["bought"] = x.buys.gt(0).astype(int)
    x["wallet_held"] = x.held.astype(int)
    x["held"] = (x.bought - x.sold).cumsum()
    x["added"] = x.swap_buys
    x["orders"] = x.plan
    x["delayed"] = x.fails
    x["locked"] = x.reserved
    x["reserved"] = x.locked / x.nav
    assert (x.held >= 0).all() and (x.held <= x.wallet_held).all()
    return x


def annual(tag, g, **args):
    return [dict(tag=tag, **args, **row) for row in metrics.years(g)]


def resource(t, names, raw):
    return SimpleNamespace(tape=t, names=names, raw=raw)


def minutes(folder):
    with np.load(folder / "minute.npz", allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def baseline(data):
    out = []
    control = {}
    for folder in ("accounts", "route", "joint"):
        for key in ("nav", "deals", "annual"):
            tab = old.table(key, folder)
            for tag, w in OLD_NAMES.items():
                v = tab[tab.tag == w]
                if len(v):
                    assert (tag, key) not in control
                    control[tag, key] = v
    for tag, p in r.OLD.items():
        stat, g, _, logs = e.run(data, p)
        g = record(g)
        prev_g = control[tag, "nav"].set_index("day")
        assert g.index.equals(prev_g.index)
        columns = "nav cash dd gross bought used release held orders sold won reserved".split()
        delta = (g[columns] - prev_g[columns]).abs().max()
        assert delta.max() <= 1e-8, (tag, delta)
        original = control[tag, "deals"].set_index("signal")
        v = trades(data, g, logs)
        new = v.set_index("signal")
        keys = "buy sell cost growth ret gain win".split()
        assert new.index.equals(original.index) or set(new.index) == set(original.index)
        diff = (new[keys] - original[keys]).abs().max()
        assert diff.max() < 1e-8, (tag, diff)
        ref = control[tag, "annual"]
        vals = pd.DataFrame(annual(tag, g)).set_index("year")
        pri = ref[(ref.origin == FIRST) & (ref["mode"] == "matched")].set_index("year")
        fields = "gain dd n w vol win sharpe cumulative".split()
        assert set(pri.index) == set(vals.index)
        err = (pri[fields] - vals[fields]).abs().max()
        assert err.max() < 1e-8, (tag, err)
        out.append(
            dict(
                tag=tag,
                days=len(g),
                trades=len(new),
                windows=len(vals),
                max_nav=delta.max(),
                max_trade=diff.max(),
                max_year=err.max(),
            )
        )
    return pd.DataFrame(out)


def trades(data, g, logs):
    loc = data.lo(g.index[0])
    a = logs[:, :, 0].astype(int)
    active = (a > 0) & (logs[:, :, 4] > 0)
    by = defaultdict(lambda: [0.0, 0.0, 0.0, 0, 0, 0, 0.0, 0, 0.0])
    for i, k in zip(*np.nonzero(active), strict=True):
        s = a[i, k] - 1
        entry_row = logs[i, k]
        u = by[s]
        day = int(g.index[i])
        u[0] += entry_row[1]
        u[1] += entry_row[2]
        u[2] += entry_row[28]
        u[3] += int(entry_row[1] > 0)
        if entry_row[2] > 0:
            u[4] = day if not u[4] else u[4]
            u[5] += int(entry_row[12] > 0) + int(entry_row[13] > 0)
        u[6] = max(u[6], day)
        u[7] += int(entry_row[1] > 0 and entry_row[35] > 0)
        u[8] += entry_row[1] if entry_row[35] > 0 else 0.0
    out = []
    prev_nav = g.nav.shift(fill_value=1.0).to_numpy()
    for s, v in sorted(by.items()):
        amt, flow, attr, pieces, first, sales, last, swapped, affected = v
        end = loc + len(g) - 1
        token = (a[-1] == s + 1) & active[-1]
        value = logs[-1, token, 3].sum()
        remain = value > 0
        day = 0 if remain else int(last)
        ret = (flow + value) / amt - 1.0
        out.append(
            dict(
                signal=data.days[s],
                buy=data.days[s + 1],
                symbol=data.names[data.t.code[s]],
                leg=data.t.leg[s],
                pieces=pieces,
                cost=amt,
                growth=attr,
                gain=flow + value - amt,
                ret=ret,
                sell=day,
                age=(end if remain else data.lo(day)) - s,
                n_sales=sales,
                fraction=amt / prev_nav[s + 1 - loc],
                first=first,
                win=int(ret > 1e-11) if not remain else -1,
                swap=swapped,
                swap_amount=affected,
                release=flow,
                mark=value,
            )
        )
    if not out:
        # 单仓在完全拒买测试下会全程空仓。仍须验证现金未被改变。
        return pd.DataFrame(
            columns="signal buy symbol leg pieces cost growth gain ret sell age n_sales fraction first win swap swap_amount release mark".split()
        )
    return pd.DataFrame(out)


def validate(data, stat, g, banks, lots, deal):
    assert (g.cash >= -1e-9).all() and (g.nav > 0).all()
    prior = g.cash.shift(fill_value=1.0)
    assert (g.used <= g.locked.shift(fill_value=0.0) + 1e-9).all()
    assert (g.locked <= g.cash + 1e-9).all()
    np.testing.assert_allclose(
        prior + g.release - g.used, g.cash, atol=1e-9, rtol=1e-10
    )
    np.testing.assert_allclose(
        g.dd, 1 - g.nav / np.maximum.accumulate(np.maximum(1.0, g.nav)), atol=1e-10
    )
    np.testing.assert_allclose(g.cash, banks[:, :, 0].sum(axis=1), atol=1e-9)
    np.testing.assert_allclose(g.nav, g.cash + lots[:, :, 3].sum(axis=1), atol=1e-9)
    np.testing.assert_allclose(
        lots[:, :, 27].sum(axis=1), g.nav - g.nav.shift(fill_value=1.0), atol=1e-9
    )
    np.testing.assert_allclose(
        lots[:, :, 28].sum(axis=1),
        np.log(g.nav / g.nav.shift(fill_value=1.0)),
        atol=1e-9,
    )
    assert (banks[:, :, 0] >= -1e-10).all() and np.all(
        banks[:, :, 2] <= banks[:, :, 0] + 1e-10
    )
    for j in (0, 1):
        a = lots[:, 2 * j : 2 * j + 2]
        bb = banks[:, j]
        assert np.all(a[:, :, 1].sum(axis=1)[1:] <= bb[:-1, 2] + 1e-9)
        np.testing.assert_allclose(bb[:, 1], a[:, :, 3].sum(axis=1), atol=1e-9)
        omit = g.reset_index(drop=True)["reset"].eq(0).to_numpy()[1:]
        np.testing.assert_allclose(
            bb[1:, 0][omit],
            (bb[:-1, 0] + (a[1:, :, 2] - a[1:, :, 1]).sum(axis=1))[omit],
            atol=1e-9,
        )
        mark = bb[:, 4] == 2
        assert (bb[mark, 11] == 1).all() and np.all(
            (bb[mark, 2] + bb[mark, 1]) <= bb[mark, :2].sum(axis=1) * bb[mark, 7] + 1e-9
        )
    assert not np.any((lots[:, :, 1] > 0) & (lots[:, :, 2] > 0))
    assert not np.any((lots[:, :, 25] <= 1) & (lots[:, :, 2] > 0))
    assert (deal.sell.eq(0) | (deal.sell > deal.buy)).all()
    assert (deal.sell > 0).sum() == g.sold.sum() == stat.n
    assert (deal.win == 1).sum() == g.won.sum()
    assert len(deal) == g.bought.sum()
    assert abs(deal.growth.sum() - np.log(g.nav.iloc[-1])) < 1e-9
    assert abs(deal.gain.sum() - (g.nav.iloc[-1] - 1)) < 1e-9
    closed = deal[deal.sell > 0].groupby("sell")
    np.testing.assert_array_equal(closed.size().reindex(g.index, fill_value=0), g.sold)
    np.testing.assert_array_equal(
        closed.win.sum().reindex(g.index, fill_value=0), g.won
    )
    assert np.all(g.held <= 4)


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
    left, right, weights, index = r.book(t, policy)
    pack = np.stack([left, right], axis=1)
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
                from .oracle import minute_price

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

    single = weights[0, 1] == 100
    for k in np.flatnonzero(t.code[lo : lo + len(g)] >= 0):
        i = lo + k
        for j in range(1 if single else 2):
            a = banks[k, j]
            p = pack[index[i], j]
            # 即使当晚不持仓，也保存被额外过滤的首名。
            plans.append(
                dict(
                    day=t.day[i],
                    wallet=j,
                    arm=r.d.ARMS[p[0]],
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
            why = "swap" if x[35] > 0 else "entry"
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
                    quality=x[30],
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
    return stat, g, result


def intraday(data, raw, g, result):
    from research.exit_v4_20261220 import evidence

    a = resource(data.t, data.names, raw)
    host = SimpleNamespace(a=a, t=data.t)
    table = evidence.pieces(host, g, result["marks"], result["orders"])
    x = execution.intraday(a, g, table)
    assert (
        x["close_dd"] <= x["minute_dd"] + 1e-8
        and x["minute_dd"] <= x["worst_dd"] + 1e-8
    )
    return x
