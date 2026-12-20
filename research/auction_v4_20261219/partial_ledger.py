"""通过现行逐笔结算模块独立复核入选的提前卖出。整仓与部分卖单不会在同一日重复使用股数。"""

from __future__ import annotations
import numpy as np
import pandas as pd

from online.a21337 import portfolio as pf
from research.regime_v4_20261219.proof import as_order
from .partial import CONDITIONS
from .tranches import trade_tick, curve
from .verify import minute_book


def section(pos, weight):
    y = pos.copy()
    for key in ("units", "used", "reserved"):
        y[key] *= weight
    return y


def event(rule, x, pos, t, panel, q):
    num, age, route, pct = rule
    if not pct or pos["days"] < age or pos["exit_reason"] or not q[1]:
        return False
    if route and int(pos["branch"]) != (2903 if route == 1 else 1277):
        return False
    k = CONDITIONS[num]
    r, r3, body, location, ma, rho, g, g3, wide = panel
    if k in (
        "peer_negative",
        "breadth_low",
        "weak_either",
        "weak_both",
        "lag",
        "lag2",
        "lead5",
        "fail_return",
    ):
        if not np.isfinite(g + wide):
            return False
        return {
            "peer_negative": g < 0,
            "breadth_low": wide < 0.5,
            "weak_either": g < 0 or wide < 0.5,
            "weak_both": g < 0 and wide < 0.5,
            "lag": r < g,
            "lag2": r < g - 2,
            "lead5": r > g + 5,
            "fail_return": r3 < g3,
        }[k]
    if k == "up_index20":
        p = x.frame.sse.iloc[t - 19 : t + 1]
        return len(p) == 20 and p.notna().all() and p.iloc[-1] >= p.mean()
    return {
        "all": True,
        "profit5": pos["return"] > 0.05 + pf.EPS,
        "below3": pos["return"] < -0.03 - pf.EPS,
        "draw3": pos["mark"] <= pos["peak"] * (0.97 + pf.EPS),
        "range7": 100 * (q[2] - q[3]) >= 7 * q[0] > 0,
    }[k]


def ledger(data, start, rule, mode="matched", minutes=False):
    x, p, features, _ = data
    history = {2903: [], 1277: []}
    book = pf.empty()
    orders = []
    pos = origin = record = request = None
    trim_done = False
    rows, trades = [], []
    state = dict(days=0, matched=0, mark=1.0, mark_dd=0.0, worst=1.0, worst_dd=0.0)
    ratio = rule[3] * 0.01
    for t in range(x.days.searchsorted(start), len(x.days)):
        d = str(x.days[t])
        parts = []
        before = book["cash"]
        bought = sold = win = defer = trim = check = signal = 0
        gain = used = 0.0
        if orders or pos:
            assert not (orders and pos) and origin < t
            sid = abs(int(p[origin, 0]))
            loc, j = x.bars.index[sid]
            assert loc == origin and x.bars.sessions[t] == int(d)
            q = x.bars.values[t, j]
            code = str(x.stocks[sid])
            raw = (
                minute_book().get(f"{code}_{d}")
                if minutes or mode in ("minute", "repair")
                else None
            )
            if orders:
                assert t == origin + 1
                tick, req = trade_tick(q, d, code, orders[0], None, mode, raw)
                pos, info, used = pf.purchase(
                    d, str(x.days[origin]), orders[0], req, tick
                )
                orders = []
                trim_done = False
                request = None
                if pos:
                    book["cash"] -= used
                    parts.append((info, pos["units"]))
                    bought = 1
                    check = int(info["verify"])
                    record = dict(
                        signal=int(x.days[origin]),
                        code=code,
                        buy=int(d),
                        entry=info["price"],
                        equity=before,
                        invested=used,
                        received=0.0,
                        early=0,
                        early_px=0.0,
                        status=0,
                        trigger=0,
                        wait=0,
                        leg=pos["branch"],
                    )
                cash = book["cash"]
            else:
                cash = before
                assert pos["entry_day"] < d
                whole = pos["exit_reason"] or not request
                leg = pos if whole else section(pos, ratio)
                if not whole:
                    leg["exit_reason"] = "收盘减仓"
                    leg["trigger"] = request
                tick, req = trade_tick(q, d, code, None, leg, mode, raw)
                rem, info, asset = pf.sale(d, leg, tick, req)
                if rem is not None:
                    defer = int(info["kind"] == "延卖")
                    record["wait"] += defer
                    parts.append((None, pos["units"]))
                    pos = rem if whole else pf.marked(pos, d, tick)
                    if pos["exit_reason"]:
                        request = None
                else:
                    assert info["kind"] == "模型卖出" and leg["entry_day"] < d
                    check = int(info["verify"])
                    book["cash"] += asset
                    record["received"] += asset
                    parts.append((info, leg["units"]))
                    request = None
                    if not whole and ratio < 1.0:
                        pos = pf.marked(section(pos, 1.0 - ratio), d, tick)
                        parts.append((None, pos["units"]))
                        record.update(early=int(d), early_px=info["price"])
                        trim = 1
                        trim_done = True
                    else:
                        gain = record["received"] / record["invested"] - 1.0
                        win = int(gain > pf.EPS)
                        sold = 1
                        book["closed"] += 1
                        book["won"] += win
                        history[int(pos["branch"])].append(gain)
                        record.update(
                            sell=int(d),
                            price=info["price"],
                            stock=gain,
                            account=book["cash"] / record["equity"] - 1.0,
                        )
                        trades.append(record)
                        record = None
                        pos = None
            if pos and not pos["exit_reason"] and not request and not trim_done:
                if event(rule, x, pos, t, features[origin, t - origin], q):
                    request = d
                    signal = 1
                    record.update(status=rule[3], trigger=int(d))
            book["nav"] = book["cash"] + (pos["units"] * pos["mark"] if pos else 0.0)
            book["high"] = max(book["high"], book["nav"])
            book["drawdown"] = 1 - book["nav"] / book["high"]
            book["max_drawdown"] = max(book["max_drawdown"], book["drawdown"])
            if minutes and parts:
                curve(state, raw, q, cash, parts, book["nav"], int(d))
        book["positions"] = [pos] if pos else []
        pf.validate(book)
        orders, weight = as_order(x, t, p[t], history, book)
        if orders:
            origin = t
        rows.append(
            dict(
                day=int(d),
                nav=book["nav"],
                cash=book["cash"],
                drawdown=book["drawdown"],
                sold=sold,
                win=win,
                gain=gain,
                held=int(bool(pos)),
                order=int(bool(orders)),
                veto=int(p[t, 9] and not pos),
                fraction=weight,
                bought=bought,
                deferred=defer,
                verify=check,
                trim=trim,
                early_signal=signal,
                used=used,
            )
        )
    assert len(trades) == book["closed"]
    return pd.DataFrame(rows).set_index("day"), trades, state
