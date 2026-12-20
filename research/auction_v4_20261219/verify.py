"""由正式账本独立做报价、严格穿价、回款、复权盯市与退出。无入口任务调用。"""

from functools import lru_cache
import numpy as np
import pandas as pd

from online.a21337 import portfolio as pf
from tests.release import reconcile
from research.regime_v4_20261219 import proof, engine, inputs

from .config import STARTS, base, read, write, states, marked, DIRECT
from .account import simulate, run
from .evaluate import frozen

FOCUS = ("v4", "ref", "cost", "R-50", "R0", "R50")


@lru_cache(1)
def minute_book():
    p = reconcile.HERE / "sample/minute.npz"
    assert (
        reconcile.sha256(p.read_bytes()).hexdigest()
        == "f5a4e23c2b8c0f5439ca47c6c7ccef0ec96df5db64103a02c178b252f8fd3ae6"
    )
    with np.load(p, allow_pickle=False) as z:
        data = {name: z[name] for name in z.files}
    return data


def change(x, t, r):
    """从收盘原始序列直接重算开关，不依赖研究引擎的状态矩阵。"""
    family, bp, wait, k, step = r
    if k:
        assert t >= 4
        f = x.frame.iloc[t - 4 : t + 1]
        if k == -33:
            observed = f.iloc[-3:]
            nums = [round(n * s) for n, s in zip(observed.qty, observed.drop_share)]
            a, b, c = nums
            u, v, w = map(int, observed.qty)
            # 三日占比和严格小于 3/50。
            active = 50 * (a * v * w + b * u * w + c * u * v) < 3 * u * v * w
        elif k == 23:
            active = sum(f.market_vol) >= 5
        elif k == -32:
            active = sum(h / max(1, h + b) for h, b in zip(f["count"], f.broken)) < 3.5
        else:
            raise ValueError(k)
    else:
        active = True
    return [int(family), int(bp), int(wait), int(step)] if active else [0] * 4


def independent(x, p, start, r, mode, minutes=False):
    """参数独立在卖出触发当天晚间锁定。持有期不会看次日开盘和最高价。"""
    history = {2903: [], 1277: []}
    book = pf.empty()
    state = dict(days=0, matched=0, mark=1.0, mark_dd=0.0, worst=1.0, worst_dd=0.0)
    last = None
    origin = None
    trade = None
    rows, trades = [], []
    for t in range(x.days.searchsorted(start), len(x.days)):
        d = str(x.days[t])
        ticks = {}
        sent = []
        offers = []
        paid = sale = gain = ask = 0.0
        sold = win = bought = deferred = missing = 0
        if last is not None:
            holding = next(iter(book["positions"]), None)
            order = next(iter(last["orders"]), None)
            raw = None
            if order or holding:
                assert not (order and holding) and origin < t
                code = (order or holding)["code"]
                uid = abs(int(p[origin, 0]))
                loc, j = x.bars.index[uid]
                assert x.stocks[uid] == code and x.bars.sessions[
                    loc + t - origin
                ] == int(d)
                q = x.bars.values[loc + t - origin, j]
                tick, sent, offers = reconcile.quotes(
                    q,
                    d,
                    code,
                    order,
                    holding,
                    "direct" if mode in ("direct", "minute") else "matched",
                )
                if mode == "open":
                    tick["auction"] = True
                if minutes or mode in ("minute", "repair"):
                    raw = minute_book().get(f"{code}_{d}")
                if (
                    mode in ("minute", "repair")
                    and not tick["auction"]
                    and (sent or offers)
                ):
                    request = (sent or offers)[0]
                    if "limit_fen" in request and tick["open"]:
                        lim = request["limit_fen"]
                        cross = tick["open"] < lim if sent else tick["open"] > lim
                        if cross and raw is not None:
                            # 买方只改不利估价用的上界，卖方只改下界，不改严格穿价真假。
                            if sent:
                                tick["high"] = int(raw[0, 2])
                            else:
                                tick["low"] = int(raw[0, 3])
                if offers and offers[0]["submit"]:
                    ask = offers[0]["limit_fen"]
                ticks[code] = tick
            morning = dict(
                date=d, signal_day=last["date"], decisions=sent, exits=offers
            )
            old = book
            book, events = pf.settle(d, last, morning, ticks)
            assert len(events) <= 1
            for event in events:
                kind = event["kind"]
                if kind == "模型买入":
                    bought = 1
                    assert trade is None and origin + 1 == t
                    paid = round(event["price"] * 100)
                    missing = int(event["verify"])
                    trade = dict(
                        signal=int(x.days[origin]),
                        code=code,
                        buy=int(d),
                        paid=paid,
                        bid=round(event["limit"] * 100),
                        before=old["nav"],
                        capital=event["used"] / old["nav"],
                        branch="A" if p[origin, 0] > 0 else "B",
                        buy_basis=proof.label(event, d),
                        has_entry_minute=raw is not None,
                    )
                elif kind == "模型卖出":
                    assert trade and trade["code"] == code and int(d) > trade["buy"]
                    sold = 1
                    sale = event["price"] * q[7]
                    gain = event["gain"]
                    win = int(gain > pf.EPS)
                    missing = int(event["verify"])
                    history[int(holding["branch"])].append(gain)
                    trade.update(
                        trigger=int(holding["trigger"]),
                        why=holding["exit_reason"],
                        sell=int(d),
                        offer=ask,
                        sold_fen=round(event["price"] * 100),
                        op=q[1],
                        low=q[3],
                        high=q[2],
                        minute_low=raw[0, 3] if raw is not None else np.nan,
                        minute_high=raw[0, 2] if raw is not None else np.nan,
                        delay=holding["failed_exits"],
                        offer_type=holding["offer"][0],
                        stock=gain,
                        account=book["nav"] / trade["before"] - 1,
                        sell_basis=proof.label(event, d),
                    )
                    trades.append(trade)
                    trade = None
                elif kind == "延卖":
                    deferred = 1
                if minutes and (holding or bought):
                    reconcile.intraday(
                        book, old, event, q, None if raw is None else raw[:, 1:], state
                    )
            if book["positions"]:
                pos = book["positions"][0]
                if pos["trigger"] == d:
                    # 研究单改变内存中的模拟参数，不改正式持仓或其他日期原件。
                    pos["offer"] = change(x, t, r)
        planned, fraction = proof.as_order(x, t, p[t], history, book)
        if planned:
            origin = t
        last = dict(
            date=d,
            next_day=str(x.days[t + 1]) if t + 1 < len(p) else "",
            account=book,
            orders=planned,
            has_buy=bool(planned),
            has_sell=any(pos["exit_reason"] for pos in book["positions"]),
        )
        rows.append(
            dict(
                day=int(d),
                nav=book["nav"],
                cash=book["cash"],
                drawdown=book["drawdown"],
                sold=sold,
                win=win,
                gain=gain,
                held=int(bool(book["positions"])),
                order=int(bool(planned)),
                veto=int(bool(p[t, engine.VETO]) and not book["positions"]),
                fraction=fraction,
                bought=bought,
                paid=paid,
                sale=sale,
                limit_sell=ask,
                deferred=deferred,
                verify=missing,
            )
        )
    return pd.DataFrame(rows).set_index("day"), trades, state


def timing(x, p, m, r, stage):
    """所有日期均截断结算行情，并对滚动特征在若干长短边界上重建。"""
    length = len(x.days)
    start = int(x.days.searchsorted(20110101)) if stage else 0
    full = run(x.days, x.bars, p, m, np.array([r]), start, length, 0, True)[-1]
    for k in range(start + 1, length + 1):
        b = inputs.Quotes(x.bars.values[:k], x.bars.index, x.bars.sessions[:k])
        sub = run(x.days[:k], b, p[:k], m[:k], np.array([r]), start, k, 0, True)[-1]
        assert np.array_equal(full[: k - start], sub, equal_nan=True), (stage, r, k)
    return (length - start) * (length - start + 1) // 2


def check():
    rules = frozen()
    checks, items, clock = [], [], []
    for early in (False, True):
        x = read(early)
        m = states(x)
        p = base(x)
        # 以官方分支实现独立取首名，不采用上一轮的附加降温压价和高板减仓。
        # 2010 年仅为给第一年滚动窗口预热，历史首 60 行尚没有有效市场门。
        start = int(x.days.searchsorted(20110101)) if early else 0
        v = p.copy()
        v[start:] = proof.canonical(x.section(x.days[start]))
        v[:, engine.CAP] = np.where(x.frame.above20 >= 0.5, -50, 0)
        v[:, engine.NORMAL] = 0.5
        v[:, engine.LOW] = 0.25
        np.testing.assert_array_equal(p, v)
        stops = sorted(
            {1, 4, 5, 6, 19, 20, 21, 59, 60, 61, len(p) - 1, *range(2, len(p), 47)}
        )
        for k in stops:
            part = x.section(0, x.days[k])
            np.testing.assert_array_equal(states(part), m[:k])
            np.testing.assert_array_equal(base(part), p[:k])
        for name in FOCUS:
            r = rules[name]
            lines = timing(x, p, m, r, early)
            clock.append(
                dict(
                    early=early,
                    tag=name,
                    quotes_cuts=len(p) - start,
                    rows=lines,
                    gate_cuts=len(stops),
                )
            )
            for s in (STARTS[-1],) if early else STARTS[:-1]:
                for mode in ("matched", "open", "direct", "repair", "minute"):
                    use = s >= 20200101 and mode == "matched"
                    g, ts, state = independent(x, v, s, r, mode, minutes=use)
                    err = np.nan
                    if mode not in ("minute", "repair"):
                        f = simulate(x, r, s, mode=mode, p=p, m=m)
                        assert f.index.equals(g.index)
                        np.testing.assert_allclose(
                            f[g.columns], g, rtol=1e-10, atol=1e-10
                        )
                        err = np.max(np.abs(f[g.columns].to_numpy() - g.to_numpy()))
                    mark = marked(g)
                    checks.append(
                        dict(
                            start=s,
                            tag=name,
                            mode=mode,
                            **mark,
                            error=err,
                            minutes=state["matched"],
                            exposed=state["days"],
                            mark_dd=state["mark_dd"] if use else np.nan,
                            worst_dd=state["worst_dd"] if use else np.nan,
                        )
                    )
                    if mode == "matched" and s in (20200101, DIRECT):
                        items.extend(dict(start=s, tag=name, **deal) for deal in ts)
    write("sales", items)
    write("prefix", clock)
    q = write("proof", checks)
    print(
        "核对完成",
        int(q.error.count()),
        q.error.max(),
        sum(c["quotes_cuts"] for c in clock),
        sum(c["rows"] for c in clock),
    )
    print(
        q[(q.start == 20200101) & (q["mode"] == "matched")][
            ["tag", "minutes", "exposed", "dd", "mark_dd", "worst_dd"]
        ]
    )


if __name__ == "__main__":
    check()
