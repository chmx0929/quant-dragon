"""拆单对照。逐个调用正式的买、卖、盯市和报价函数，再在独立账上合并。

不运行发布任务。两档均由前一晚决定预算，同一证券不增加仓位上限。所有卖单完结后
才记一次股票收益和释放单仓。成交明细与正式系统按单只单价建账的格式不同。
"""

from __future__ import annotations
from math import isclose
import numpy as np
import pandas as pd

from tests.release import reconcile
from online.a21337 import portfolio as pf
from research.regime_v4_20261219.proof import as_order
from .config import STARTS, DIRECT, read, base, states, marked, write, ZERO
from .account import simulate
from .study import OFFER, cooling
from .neighborhood import split
from .verify import change, minute_book
from .evaluate import intervals

SPLITS = {
    "v4": (0.0, 0.0),
    "half_buy": (0.5, 0.0),
    "sell25": (0.0, 1.0),
    "full": (1.0, 1.0),
    "half": (0.5, 1.0),
    "half_both": (0.5, 0.5),
    "quarter": (0.25, 1.0),
    "full_half": (1.0, 0.5),
}


def curve(state, raw, q, cash, events, nav, d):
    """分钟内先取高再取低。成交前后只计算该档实际暴露的部分，最后一分钟与日账闭合。"""
    if q[1] <= 0:
        return
    state["days"] += 1
    if raw is None:
        bars = q[1:5].reshape(1, 4)
    else:
        state["matched"] += 1
        bars = raw[:, 1:]
    paths = np.full((3, len(bars)), cash)
    for e, units in events:
        val = bars[:, 1:].astype(float).T.copy()
        if e is not None:
            amount = round(100 * e["price"])
            limit = round(100 * e["limit"])
            incoming = e["kind"] == "模型买入"
            take = np.flatnonzero(val[1] < limit if incoming else val[0] > limit)
            assert len(take), (e, q)
            hit = take[0]
            if incoming:
                val[:, :hit] = amount
                val[0, hit] = max(amount, val[0, hit])
                val[1, hit] = min(amount, val[1, hit])
            else:
                val[:, hit:] = amount
                if hit or not e["auction"] or q[1] == limit:
                    val[0, hit] = max(amount, bars[hit, 1])
                    val[1, hit] = min(amount, bars[hit, 2])
        paths += val * (units * 0.01 * q[7])
    assert isclose(paths[-1, -1], nav, abs_tol=2e-9), (d, paths[-1, -1], nav)
    for key, top, bottom in (
        ("mark", paths[2], paths[2]),
        ("worst", paths[0], paths[1]),
    ):
        high = np.maximum.accumulate(np.maximum(top, state[key]))
        path = 1 - bottom / high
        if path.max() > state[key + "_dd"]:
            i = path.argmax()
            state.update(
                {
                    key + "_dd": path[i],
                    key + "_day": d,
                    key + "_hhmm": int(raw[i, 0]) if raw is not None else 0,
                }
            )
        state[key] = high[-1]


def trade_tick(q, d, code, order, held, mode, raw):
    typ = "direct" if mode in ("direct", "minute") else "matched"
    tick, pending, exits = reconcile.quotes(q, d, code, order, held, typ)
    request = next(iter(pending or exits), None)
    if mode == "open":
        tick["auction"] = True
    if request and "limit_fen" in request:
        limit = request["limit_fen"]
        if (
            mode in ("minute", "repair")
            and raw is not None
            and not tick["auction"]
            and tick["open"]
        ):
            if order and tick["open"] < limit:
                tick["high"] = int(raw[0, 2])
            elif held and tick["open"] > limit:
                tick["low"] = int(raw[0, 3])
        if mode == "miss":
            if order and 0 < tick["low"] == limit - 1:
                request = dict(request, approved=False, reasons=["严格多穿一分压力"])
            if held and tick["high"] == limit + 1:
                request = dict(request, submit=False, note="严格多穿一分压力")
    return tick, request


def merge(fills, rawtick, d):
    merged = fills[0].copy()
    if len(fills) > 1:
        for k in ("units", "used", "reserved"):
            merged[k] = sum(a[k] for a in fills)
        cost = merged["used"] / merged["units"]
        merged.update(
            cost=cost,
            peak=cost,
            entry=cost / rawtick["factor"],
            days=0,
            trigger="",
            exit_reason="",
        )
        merged = pf.marked(merged, d, rawtick)
    return merged


def portions(pos, share):
    out = []
    weights = (
        [(0, 1 - share), (1, share)] if pos["offer"][0] and share < 1 else [(1, 1.0)]
    )
    for k, w in weights:
        if w > 0:
            part = pos.copy()
            for name in ("units", "used", "reserved"):
                part[name] *= w
            if k == 0:
                part["offer"] = [0, 0, 0, 0]
            out.append(part)
    return out


def ledger(
    x,
    p,
    start,
    weights,
    mode="matched",
    minute=False,
    bp=50,
    offer=OFFER,
    scale=None,
    flag=None,
    allow=None,
):
    z = x.frame["count"].to_numpy(int)
    book = pf.empty()
    pos = signal = record = None
    history = {2903: [], 1277: []}
    a, b = weights
    assert 0 <= a <= 1 and 0 <= b <= 1
    orders, owned = [], []
    rows, trades, tickets = [], [], []
    state = dict(days=0, matched=0, mark=1.0, mark_dd=0.0, worst=1.0, worst_dd=0.0)
    for t in range(int(x.days.searchsorted(start)), len(x.days)):
        d = str(x.days[t])
        before = book["cash"]
        sold = bought = deferred = won = verify = 0
        gain = 0.0
        parts = []
        if orders or owned:
            assert not (orders and owned) and signal < t
            uid = abs(int(p[signal, 0]))
            k, j = x.bars.index[uid]
            assert x.bars.sessions[k + t - signal] == int(d)
            q = x.bars.values[k + t - signal, j]
            code = str(x.stocks[uid])
            raw = (
                minute_book().get(f"{code}_{d}")
                if minute or mode in ("minute", "repair")
                else None
            )
            if orders:
                filled = []
                assert signal + 1 == t
                for leg in orders:
                    tick, req = trade_tick(q, d, code, leg, None, mode, raw)
                    pos, event, used = pf.purchase(
                        d, str(x.days[signal]), leg, req, tick
                    )
                    tickets.append(
                        dict(
                            signal=x.days[signal],
                            code=code,
                            day=int(d),
                            side="B",
                            limit=req.get("limit_fen"),
                            kind=event["kind"],
                            cap=leg["cap_bp"],
                            reserve=leg["budget"] / book["nav"],
                            paid=event.get("price", 0),
                            market=q[1],
                            extreme=q[3],
                            verified=q[12],
                        )
                    )
                    if pos is not None:
                        parts.append((event, pos["units"]))
                        filled.append(pos)
                        verify += int(event["verify"])
                        book["cash"] -= used
                orders = []
                if filled:
                    bought = 1
                    owned = [merge(filled, tick, d)]
                    pos = owned[0]
                    record = dict(
                        signal=int(x.days[signal]),
                        code=code,
                        buy=int(d),
                        equity=book["nav"],
                        committed=pos["used"] / book["nav"],
                        spent=pos["used"],
                        received=0.0,
                        entry=pos["entry"],
                        buy_fills=len(filled),
                        sell_fills=0,
                        wait=0,
                    )
                cash = book["cash"]
            else:
                remaining = []
                assert record["buy"] < int(d)
                for leg in owned:
                    tick, req = trade_tick(q, d, code, None, leg, mode, raw)
                    pos, event, asset = pf.sale(d, leg, tick, req)
                    if req:
                        tickets.append(
                            dict(
                                signal=x.days[signal],
                                code=code,
                                day=int(d),
                                side="S",
                                limit=req.get("limit_fen"),
                                kind=event["kind"],
                                cap=leg["offer"][1],
                                reserve=leg["used"] / record["spent"],
                                paid=event.get("price", 0),
                                market=q[1],
                                extreme=q[2],
                                verified=q[12],
                            )
                        )
                    if pos is None:
                        verify += int(event["verify"])
                        record["received"] += asset
                        record["sell_fills"] += 1
                        parts.append((event, leg["units"]))
                        book["cash"] += asset
                    else:
                        remaining.append(pos)
                        parts.append((None, leg["units"]))
                        deferred |= int(event["kind"] == "延卖")
                record["wait"] += deferred
                owned = remaining
                if not owned:
                    gain = record["received"] / record["spent"] - 1.0
                    won = int(gain > pf.EPS)
                    sold = 1
                    history[int(leg["branch"])].append(gain)
                    book["won"] += won
                    book["closed"] += 1
                    record.update(
                        sell=int(d),
                        stock=gain,
                        account=book["cash"] / record["equity"] - 1.0,
                    )
                    trades.append(record)
                    record = None
                cash = before
            if owned and owned[0]["trigger"] == d:
                assert len(owned) == 1
                adjusted = change(x, t, offer) if b > 0 else [0] * 4
                if (flag is not None and flag[t]) or (
                    allow is not None and not allow(owned[0])
                ):
                    adjusted = [0] * 4
                owned[0]["offer"] = adjusted
                record.update(trigger=int(d), negotiated=bool(adjusted[0]))
                owned = portions(owned[0], b)
            book["nav"] = book["cash"] + sum(u["units"] * u["mark"] for u in owned)
            book["high"] = max(book["nav"], book["high"])
            book["drawdown"] = 1 - book["nav"] / book["high"]
            book["max_drawdown"] = max(book["max_drawdown"], book["drawdown"])
            if minute and parts:
                curve(state, raw, q, cash, parts, book["nav"], int(d))
        # 合并成一个头寸检查账户，分档只为次晨卖出申报的去向不同。
        if len(owned) > 1:
            agg = owned[0].copy()
            for k in ("used", "reserved", "units"):
                agg[k] = sum(y[k] for y in owned)
            assert all(
                o["mark"] == agg["mark"] and o["cost"] == agg["cost"] for o in owned
            )
            book["positions"] = [agg]
        else:
            book["positions"] = owned.copy()
        pf.validate(book)
        request, frac = as_order(x, t, p[t], history, book)
        if request:
            assert not owned
            signal = t
            item = request[0]
            if scale is not None:
                item["budget"] *= scale[t]
                frac *= scale[t]
            cool = t >= 60 and 60 * sum(z[t - 19 : t + 1]) < 19 * sum(z[t - 60 : t])
            if cool and a > 0:
                if a < 1.0:
                    orders.append(dict(item, budget=item["budget"] * (1.0 - a)))
                orders.append(
                    dict(item, budget=item["budget"] * a, cap_bp=item["cap_bp"] - bp)
                )
            else:
                orders.append(item)
        rows.append(
            dict(
                day=int(d),
                nav=book["nav"],
                cash=book["cash"],
                drawdown=book["drawdown"],
                sold=sold,
                win=won,
                gain=gain,
                held=int(bool(owned)),
                order=int(bool(orders)),
                fraction=frac,
                bought=bought,
                deferred=deferred,
                verify=verify,
                veto=int(p[t, 9] and not owned),
            )
        )
    assert len(trades) == book["closed"]
    return pd.DataFrame(rows).set_index("day"), trades, tickets, state


def run():
    rows, details, annual, tickets = [], [], [], []
    for early in (False, True):
        x = read(early)
        m = states(x)
        p = base(x)
        for tag, (a, b) in SPLITS.items():
            c = split(p, cooling(x.frame["count"]), 50, a)
            for s in STARTS[-1:] if early else STARTS[:-1]:
                for mode in ("matched", "direct", "open", "miss", "repair", "minute"):
                    audit = mode == "matched" and s >= 20200101
                    f, tr, ts, state = ledger(x, p, s, (a, b), mode, minute=audit)
                    err = np.nan
                    if b in (0, 1) and mode not in ("repair", "minute"):
                        z = simulate(
                            x, OFFER if b else ZERO, s, mode=mode, p=p, m=m, changes=c
                        )
                        cols = [col for col in f.columns if col != "verify"]
                        np.testing.assert_allclose(
                            f[cols], z[cols], rtol=1e-9, atol=1e-10
                        )
                        err = np.max(np.abs(f[cols].to_numpy() - z[cols].to_numpy()))
                    item = dict(tag=tag, start=s, mode=mode, **marked(f), max_error=err)
                    if audit:
                        item.update(state)
                        item["exposed"] = state["days"]
                        item["days"] = len(f)
                        if s in (20200101, DIRECT):
                            annual.extend(
                                dict(tag=tag, start=s, **row) for row in intervals(f)
                            )
                        if s == 20200101 and tag in ("half", "half_both", "v4"):
                            details.extend(dict(tag=tag, **r) for r in tr)
                            tickets.extend(dict(tag=tag, **r) for r in ts)
                    rows.append(item)
    write("split_trades", details)
    write("split_tickets", tickets)
    write("split_yearly", annual)
    z = write("split", rows)
    print("逐日交叉账户", z.max_error.count(), z.max_error.max())
    print(
        z[(z["mode"] == "matched") & (z.start == 20200101)][
            [
                "tag",
                "n",
                "w",
                "gain",
                "dd",
                "mark_dd",
                "worst_dd",
                "worst_day",
                "worst_hhmm",
            ]
        ]
        .round(5)
        .to_string(index=False)
    )


if __name__ == "__main__":
    run()
