"""用原始报价和分批卖出数量重新对账。复核只读阶段明细，账户估值不依赖运行时的 NAV。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np

from .. import common as c
from ..inputs import DIRECT, FIRST
from . import library as lib


def ledger(stx, plans, orders, nav, deals, out):
    # 按每张计划的冻结额与报价反求复权份额，再把每批份额独立盯市到卖出前一日。
    smap = {n: j for j, n in enumerate(stx.names)}
    z = stx.t
    nrows = 0
    largest = 0
    count = 0
    stocks = 0
    for (label, key), p in plans.groupby(["start", "tag"], sort=False):

        def part(x):
            return x[(x["start"] == label) & (x.tag == key)]

        days = part(nav)
        x0 = stx.lo(days.day.iloc[0])
        kmap = {day: j for j, day in enumerate(days.day)}
        worst = 0.0
        daily = np.zeros((len(days), 4))
        planned = {}
        for item in p.itertuples():
            assert item.freeze >= 0 and item.freeze <= item.cash + 1e-8
            daily[kmap[item.day], 0] += item.freeze
            if item.freeze > 0:
                pk = item.day, item.wallet, item.symbol
                assert pk not in planned
                planned[pk] = item.freeze
        units = {}
        paid = defaultdict(float)
        got = defaultdict(float)
        for item in part(orders).sort_values("day", kind="stable").itertuples():
            code = smap[item.symbol]
            sgn = item.signal, item.wallet, item.symbol
            i = kmap[item.day]
            if item.action == "buy":
                assert sgn in planned
                budget0 = planned.pop(sgn)
                if not item.px:
                    continue
                start_units = budget0 / (item.quote * 0.01 * z.bars[x0 + i, code, 7])
                assert sgn not in units
                units[sgn] = [start_units, 0.0, i]
                paid[item.signal] += item.px / item.quote * budget0
                daily[i, 1] += item.px / item.quote * budget0
            else:
                if not item.px:
                    continue
                info = units[sgn]
                assert info[-1] < i
                removed = item.ratio * info[0]
                v = removed * item.px * 0.01 * z.bars[x0 + i, code, 7]
                info[1] += removed
                got[item.signal] += v
                daily[i, 2] += v
                daily[info[-1] : i, 3] += (
                    removed * z.bars[x0 + info[-1] : x0 + i, code, 8]
                )
                stocks += 1
        assert not planned
        for gross, sold, i in units.values():
            assert abs(gross - sold) < 1e-9
        cash = 1 + np.cumsum(daily[:, 2] - daily[:, 1])
        assert (cash >= -1e-9).all()
        assets = cash + daily[:, 3]
        for mine, theirs in (
            (daily[:, 0], days.locked),
            (daily[:, 1], days.used),
            (daily[:, 2], days.release),
            (assets, days.nav),
            (cash, days.cash),
        ):
            gap = np.max(np.abs(mine - theirs.to_numpy()))
            largest = max(largest, gap)
            worst = max(worst, gap)
            assert gap < 1e-8, (label, key, gap)
        g0 = part(deals)
        assert len(g0) == len(paid) == len(got)
        for u1 in g0.itertuples():
            assert (
                abs(paid[u1.signal] - u1.cost) < 1e-8
                and abs(got[u1.signal] / paid[u1.signal] - 1 - u1.ret) < 1e-8
            )
            if u1.sell:
                assert int(got[u1.signal] > paid[u1.signal] * (1 + 1e-11)) == u1.win
        assert (daily[:, 1] <= np.r_[0, daily[:-1, 0]] + 1e-8).all()
        assert (daily[:, 1] <= np.r_[1, cash[:-1]] + 1e-8).all()
        assert abs(daily[-1, 3]) < 1e-9
        out["cash"].append(
            dict(
                tag=key,
                start=label,
                days=len(assets),
                n=len(g0),
                delta=worst,
                cash_min=cash.min(),
                cash_before_sales=np.min(np.r_[1, cash[:-1]] - daily[:, 1]),
                gain=assets[-1] - 1,
                dd=float(
                    np.max(1 - assets / np.maximum.accumulate(np.r_[1, assets])[1:])
                ),
            )
        )
        count += len(g0)
        nrows += len(assets)
    assert count == len(deals) and nrows == len(nav)
    print("重建净值", nrows, count, stocks, largest, flush=True)


def tickets(stx, raw, o, g, nav, out):
    # 买时不是收盘价，卖时也不能使用尚未到达的价格。只有交易日到来时才判成交。
    days0 = {int(p): ii for ii, p in enumerate(stx.days)}
    sec = {v: j for j, v in enumerate(stx.names)}
    assert o.tag.nunique() == len(lib.ALL)
    assert (o.day > o.decided).all()
    assert (o.st == 0).all()
    assert o.symbol.str.match("^(60[0135][0-9]{3}[.]SH|00[0123][0-9]{3}[.]SZ)$").all()
    off = 0
    cross = 0
    balances = {}
    count_unknown = []
    max_gap = 0
    for row in o.itertuples():
        key = row.tag, row.start, row.wallet, row.signal, row.symbol
        i, c0 = days0[row.day], sec[row.symbol]
        s = days0[row.signal]
        bar = stx.t.bars[i, c0]
        buy = row.action == "buy"
        assert i - s == row.age and row.age >= (1 if buy else 2)
        assert row.signal <= row.decided < row.day
        assert np.array_equal(
            bar[[0, 1, 2, 3, 5, 6]],
            [row.ref, row.open, row.high, row.low, row.upper, row.floor],
        )
        if buy:
            assert row.day == row.due and i == s + 1
            expect = min(row.upper - 1, (row.ref * (10000 - row.bp) - 1) // 10000)
            if row.quote != expect:
                assert not row.quote and (not row.allowed or expect < row.floor)
        else:
            expect = (
                row.floor
                if row.bp < 0
                else min(
                    row.upper - 1,
                    max(row.floor, (row.ref * (10000 + row.bp) + 9999) // 10000),
                )
            )
            assert row.quote == expect and row.day >= row.due
            assert key in balances and row.day > balances[key][0]
        if row.px <= 0:
            continue
        assert row.allowed and row.executable
        assert row.floor <= row.px <= row.upper and row.low <= row.px <= row.high
        assert (
            row.low < row.quote and row.px <= row.quote
            if buy
            else row.high > row.quote and row.px >= row.quote
        )
        auction = bool(bar[12]) and (
            row.open < row.quote if buy else row.open > row.quote
        )
        if auction:
            assert row.day >= DIRECT and row.px == row.open
            off += 1
        else:
            vv = raw[f"{row.symbol}_{row.day}"]
            crossed = vv[:, 3] < row.quote if buy else vv[:, 2] > row.quote
            assert crossed.any() and sum(crossed) == row.depth
            assert row.px == (
                min(row.quote, row.high) if buy else max(row.quote, row.low)
            )
            if not np.any((vv[:, 3] <= row.px) & (vv[:, 2] >= row.px)):
                count_unknown.append((row.tag, row.start, row.day, row.symbol, row.px))
            cross += 1
        if buy:
            assert key not in balances
            balances[key] = [row.day, row.px * bar[7], 0.0, 0.0]
        else:
            bal = balances[key]
            bal[2] += row.ratio
            bal[3] += row.ratio * row.px * bar[7]
            assert bal[2] <= 1.0000001
    group = g.set_index(["tag", "start", "signal", "symbol"], verify_integrity=True)
    for (tag, start, side, sig, ticker), (day, cost, qty, amt) in balances.items():
        info = group.loc[tag, start, sig, ticker]
        assert info.buy == day
        if info.sell:
            assert abs(qty - 1.0) < 1e-8
        else:
            raise AssertionError(tag)
        if info.sell and info.pieces == 1:
            max_gap = max(max_gap, abs((amt / cost - 1.0) - info.ret))
        assert info.sell == 0 or info.sell > day
    assert max_gap < 1.0e-8
    assert len(count_unknown) == 0
    out["execution"].append(
        dict(
            orders=len(o),
            entries=len(balances),
            auction=off,
            minute=cross,
            unpriced=len(count_unknown),
            max_gap=max_gap,
        )
    )
    for (tag, first), x in nav.groupby(["tag", "start"]):
        assert not x.day.duplicated().any() and len(x) == (
            887 if first == FIRST else 456
        )
        assert (
            np.max(np.abs(x.cash - x.cash.shift(fill_value=1) + x.used - x.release))
            < 1e-8
        )
        assert (x.cash >= -1e-8).all() and np.max(
            x.used - x.locked.shift(fill_value=0)
        ) < 1e-8
        assert x.gross.max() <= 1.0 + 1e-8
        assert (
            np.max(
                np.abs(
                    x.dd.values
                    - 1
                    + x.nav.values / np.maximum.accumulate(np.r_[1, x.nav.values])[1:]
                )
            )
            < 1e-8
        )


def run(data, raw, t):
    out = c.collection()
    src = c.strict(data)
    ledger(src, t["plans"], t["orders"], t["nav"], t["deals"], out)
    tickets(src, raw, t["orders"], t["deals"], t["nav"], out)
    return c.join(out)
