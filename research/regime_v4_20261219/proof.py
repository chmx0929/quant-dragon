"""第二套结算。用线上账户函数读取当日价格及昨日已确定计划，不向任何生产接口写入。"""

from __future__ import annotations
from collections import Counter
from math import prod
import numpy as np
import pandas as pd
from online.a21337 import portfolio as pf, model
from tests.release import reconcile as audit
from .engine import (
    simulate,
    metrics,
    SID,
    CAP,
    HOLD,
    TRAIL,
    PROFIT,
    NORMAL,
    LOW,
    WINDOW,
    EXIT,
    STOP,
    VETO,
)
from .validation import COLD, prepare, persist, ASSUME
from .nested import all_plans
from .revisit import full_book
from .inputs import DIRECT


def canonical(x):
    """只用原始市场栏和同一收盘日的两个原首名重建报价、预算和退出。"""
    rows = []
    for t, row in enumerate(x.frame.itertuples()):
        # pandas 的 count 列可能与 tuple 的方法同名，明确从原表读取家数。
        leg, opened = model.branch(
            dict(
                above20=row.above20,
                advance=row.advance,
                market_vol=row.market_vol,
                sentiment=int(row.score),
                limit_up=int(x.frame["count"].iat[t]),
            )
        )
        a = leg.buy == 2903
        symbol = int(x.ids[t, 0 if a else 1]) if opened else 0
        invalid = bool(symbol and a and not x.features[symbol, 12] >= 5)
        pick = 0 if invalid else symbol if a else -symbol
        # 比值用有理数交叉相乘，绕开浮点阈值比较。
        if t >= 60:
            m = x.frame["count"]
            cold = 60 * int(m.iloc[t - 19 : t + 1].sum()) < 19 * int(
                m.iloc[t - 60 : t].sum()
            )
        else:
            cold = False
        hot = t >= 4 and int(x.frame.board.iloc[t - 4 : t + 1].sum()) >= 60
        rows.append(
            [
                pick,
                (-50 if a else 0) - 50 * int(cold),
                6 if a else 4,
                0 if a else 3,
                0,
                0.25 if hot else 0.5,
                0.125 if hot else 0.25,
                12,
                0,
                int(invalid),
                0,
            ]
        )
    return np.asarray(rows, float)


def label(e, day):
    kind = pf.fill_basis(e)
    if kind == "开盘竞价":
        return "直接竞价" if int(day) >= DIRECT else "开盘代理"
    return kind


def as_order(x, t, params, history, book):
    i = int(params[SID])
    if i == 0 or book["positions"]:
        return [], 0.0
    branch = 2903 if i > 0 else 1277
    code = str(x.stocks[abs(i)])
    k = int(params[WINDOW])
    previous = history[branch]
    shrink = (
        k > 0 and len(previous) >= k and prod(1 + v for v in previous[-k:]) < 1 - pf.EPS
    )
    fraction = float(params[LOW if shrink else NORMAL])
    terms = [int(params[h]) for h in (HOLD, TRAIL, PROFIT, STOP)]
    budget = pf.budget(book, 1, 0, round(fraction * 10000))
    assert 0 < budget <= book["cash"] * 0.50000001 and int(params[CAP]) <= 0
    order = dict(
        code=code,
        name=code,
        branch=str(branch),
        cap_bp=int(params[CAP]),
        budget=budget,
        exit=terms,
        offer=[0, 0, 0, 0],
    )
    return [order], fraction


def account(x, p, start, mode, minute=False):
    """重做每一日的预留、委托、买卖、资金、持仓盯市和退出管理。"""
    assert not np.any(p[:, EXIT])
    history = {2903: [], 1277: []}
    book = pf.empty()
    state = dict(days=0, matched=0, mark=1.0, mark_dd=0.0, worst=1.0, worst_dd=0.0)
    previous = origin = None
    record = None
    rows = []
    trades = []
    totals = Counter()
    for t in range(x.days.searchsorted(start), len(x.days)):
        day = str(x.days[t])
        sold = bought = win = 0
        paid = sale = gain = 0.0
        if previous is not None:
            order = next(iter(previous["orders"]), None)
            holding = next(iter(book["positions"]), None)
            ticks = {}
            orders = []
            exits = []
            if order or holding:
                assert not (order and holding) and origin < t
                uid = abs(int(p[origin, SID]))
                code = str(x.stocks[uid])
                assert code == (order or holding)["code"]
                loc, j = x.bars.index[uid]
                assert (
                    x.bars.sessions[loc] == x.days[origin]
                    and x.bars.sessions[loc + t - origin] == x.days[t]
                )
                q = x.bars.values[loc + t - origin, j]
                tick, orders, exits = audit.quotes(q, day, code, order, holding, mode)
                ticks[code] = tick
            morning = dict(
                date=day, signal_day=previous["date"], decisions=orders, exits=exits
            )
            old = book
            book, events = pf.settle(day, previous, morning, ticks)
            assert len(events) <= 1
            for e in events:
                if e["kind"] == "模型买入":
                    assert (
                        record is None
                        and t == origin + 1
                        and q[3] < e["limit"] * 100 - 1e-6
                    )
                    paid = round(e["price"] * 100)
                    bought = 1
                    record = dict(
                        signal=int(x.days[origin]),
                        symbol=code,
                        branch=int(order["branch"]),
                        buy=int(day),
                        cap=int(p[origin, CAP]),
                        reference=q[0] / 100,
                        bid=e["limit"],
                        entry=e["price"],
                        entered=label(e, day),
                        reserved=order["budget"] / old["nav"],
                        invested=e["used"] / old["nav"],
                        order_nav=old["nav"],
                        term=order["exit"][0],
                    )
                    totals["in_" + record["entered"]] += 1
                elif e["kind"] == "模型卖出":
                    assert (
                        holding["entry_day"] < day
                        and record
                        and record["symbol"] == code
                    )
                    assert q[2] > e["limit"] * 100 + 1e-6
                    sale = e["price"] * q[7]
                    gain = e["gain"]
                    sold = 1
                    win = int(gain > pf.EPS)
                    history[int(holding["branch"])].append(gain)
                    record.update(
                        exit_trigger=int(holding["trigger"]),
                        reason=holding["exit_reason"],
                        sell=int(day),
                        ask=e["limit"],
                        sold_at=e["price"],
                        sold_by=label(e, day),
                        stock_return=gain,
                        account_change=book["nav"] / record["order_nav"] - 1,
                        exit_nav=book["nav"],
                        deferred=holding.get("failed_exits", 0),
                    )
                    totals["out_" + record["sold_by"]] += 1
                    trades.append(record)
                    record = None
                elif e["kind"] == "延卖":
                    totals["deferred"] += 1
                if minute and (holding or bought):
                    audit.intraday(book, old, e, q, audit.bars(code + "_" + day), state)
        planned, fraction = as_order(x, t, p[t], history, book)
        if planned:
            origin = t
        previous = dict(
            date=day,
            next_day=str(x.days[t + 1]) if t + 1 < len(p) else "",
            account=book,
            orders=planned,
            has_buy=bool(planned),
            has_sell=any(v["exit_reason"] for v in book["positions"]),
        )
        rows.append(
            dict(
                day=int(day),
                nav=book["nav"],
                cash=book["cash"],
                drawdown=book["drawdown"],
                sold=sold,
                win=win,
                gain=gain,
                held=int(bool(book["positions"])),
                order=int(bool(planned)),
                veto=int(bool(p[t, VETO]) and not book["positions"]),
                fraction=fraction,
                bought=bought,
                paid=paid,
                sale=sale,
            )
        )
    return pd.DataFrame(rows).set_index("day"), trades, dict(totals), state


def run():
    audit_rows = []
    transactions = []
    minute_rows = []
    for early in (False, True):
        b = full_book(early)
        x = b.x
        plans = {**prepare(b), **all_plans(b, walk=not early)}
        independently = canonical(x)
        np.testing.assert_array_equal(plans["L50H"], independently)
        plans["L50H"] = independently
        for start, period in COLD.items():
            if (start < 20170101) != early:
                continue
            for code, p in plans.items():
                for mode in ASSUME:
                    f = simulate(x, p, start=start, mode=mode)
                    do_minute = period == "standard" and mode == "matched"
                    pf_log, events, counts, state = account(
                        x, p, start, mode, do_minute
                    )
                    expect = f[pf_log.columns].to_numpy()
                    actual = pf_log.to_numpy()
                    np.testing.assert_array_equal(pf_log.index, f.index)
                    np.testing.assert_allclose(
                        actual,
                        expect,
                        atol=2e-10,
                        rtol=0,
                        err_msg=f"{code}/{start}/{mode}",
                    )
                    maxdiff = np.abs(actual - expect).max()
                    audit_rows.append(
                        dict(
                            code=code,
                            period=period,
                            mode=mode,
                            days=len(f),
                            maxdiff=maxdiff,
                            n=len(events),
                            **counts,
                        )
                    )
                    if period == "standard" and code in (
                        "V4",
                        "L50H",
                        "L50",
                        "H12",
                        "L30H",
                    ):
                        transactions.extend(
                            [dict(code=code, mode=mode, **r) for r in events]
                        )
                        if do_minute:
                            state["priced_days"] = state.pop("days")
                            minute_rows.append(
                                dict(code=code, mode=mode, **metrics(f), **state)
                            )
                            for m in ("minute", "single"):
                                q, _, _, _ = account(x, p, start, m)
                                q["verify"] = 0
                                q["deferred"] = 0
                                minute_rows.append(
                                    dict(
                                        code=code,
                                        mode=m,
                                        **{
                                            k: v
                                            for k, v in metrics(q).items()
                                            if k not in ("deferred", "verify")
                                        },
                                    )
                                )
            print("完成", period, len(plans), flush=True)
    df = persist("reconciliation", pd.DataFrame(audit_rows).fillna(0))
    persist("fills", transactions)
    persist("minute", minute_rows)
    print(len(df), int(df.days.sum()), float(df.maxdiff.max()), len(transactions))


if __name__ == "__main__":
    run()
