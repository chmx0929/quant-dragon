"""只读的独立逐单复核。复用正式账本，不读取研究引擎生成的信号日程和持仓。"""

from functools import lru_cache
from math import prod
from hashlib import sha256

import numpy as np
import pandas as pd

from online.a21337 import portfolio as pf
from .simulation import HERE, read, replay, metrics
from .search import shortlist
from .study import save


@lru_cache(None)
def bars(key):
    with np.load(HERE / "sample" / "minute.npz", allow_pickle=False) as z:
        return z[key][:, 1:] if key in z.files else None


def quotes(q, day, code, order, holding, mode, *, data_day=None):
    """只处理该日此前已经确定的委托。用当日上下限重新计算申报价。"""
    ref, op, high, low, close, upper, lower = map(int, q[:7])
    tick = dict(
        pre_close=ref,
        open=op,
        high=high,
        low=low,
        close=close,
        up_limit=upper,
        down_limit=lower,
        factor=float(q[7]),
        traded=op > 0,
        halted=op <= 0 or (lower < op <= upper and not q[10]),
        st=bool(q[14]),
        auction=bool(q[12]),
    )
    ok = 0 < lower < ref < upper < 9999900
    verdicts = []
    exits = []
    if order:
        ok = bool(ok and q[9])
        request = dict(code=code, approved=ok, reasons=[] if ok else ["风险或行情"])
        if ok:
            request.update(
                reference_fen=ref,
                limit_fen=pf.limit_price(ref, lower, upper, order["cap_bp"]),
                floor_fen=lower,
                ceiling_fen=upper,
            )
        verdicts.append(request)
    elif holding["exit_reason"]:
        assert holding["entry_day"] < day
        request = dict(code=code, submit=ok, entry_day=holding["entry_day"])
        if ok:
            request.update(
                reference_fen=ref,
                limit_fen=pf.offer_price(holding, ref, lower, upper),
                floor_fen=lower,
                ceiling_fen=upper,
            )
        exits.append(request)
    data_day = data_day or day
    if mode != "matched" and data_day < "20250116":
        tick["auction"] = False
        if mode in ("minute", "single") and ok and (verdicts or exits):
            limit = request["limit_fen"]
            if op and (op < limit if order else op > limit):
                raw = bars(code + "_" + data_day)
                if raw is not None and (mode == "minute" or raw[0, 1] == raw[0, 2]):
                    # 严格穿过限价后才改变估价，穿价证据本身不得改变。
                    if order:
                        tick["high"] = int(raw[0, 1])
                    else:
                        tick["low"] = int(raw[0, 2])
    return tick, verdicts, exits


def intraday(book, old, evt, q, bar, state):
    """日内顺序按分钟先后。单根 K 内以先高后低给出不利上界。"""
    if not q[1]:
        return
    state["days"] += 1
    if bar is not None:
        state["matched"] += 1
    else:
        bar = q[1:5].reshape(1, 4)
    op, high, low, close = bar.astype(float).T.copy()
    buying = evt["kind"] == "模型买入"
    selling = evt["kind"] == "模型卖出"
    if buying or selling:
        price = round(evt["price"] * 100)
        k = round(evt["limit"] * 100)
        through = low < k if buying else high > k
        hit = np.flatnonzero(through)[0]
        if buying:
            # 不计入打到限价之前的任何高点。
            high[:hit] = low[:hit] = close[:hit] = price
            if op[0] < k and evt.get("auction"):
                assert hit == 0
            high[hit] = max(high[hit], price)
            low[hit] = min(low[hit], price)
        else:
            high[hit:] = low[hit:] = close[hit:] = price
            if hit or not evt.get("auction") or op[0] == k:
                high[hit] = max(price, bar[hit, 1])
                low[hit] = min(price, bar[hit, 2])
    account = old if selling else book
    units = account["positions"][0]["units"] * 0.01 * q[7]
    top, bot, last = [account["cash"] + x * units for x in (high, low, close)]
    assert abs(last[-1] - book["nav"]) < 1e-9
    for label, h, low_values in (("mark", last, last), ("worst", top, bot)):
        path = np.maximum.accumulate(np.maximum(h, state[label]))
        state[label] = path[-1]
        state[label + "_dd"] = max(state[label + "_dd"], np.max(1 - low_values / path))


def portion(policy, history, leg):
    if not policy.risk:
        return policy.normal
    rows = history[leg]
    if len(rows) < policy.k:
        return policy.normal
    windows = (4, 8, 12) if policy.risk == 2 else (policy.k,)
    votes = sum(prod(1 + v for v in rows[-k:]) < 1 - 1e-11 for k in windows)
    return policy.low if votes > len(windows) // 2 else policy.normal


def run(d, policy, mode="matched", start=20200101, *, production=None):
    days = d["days"]
    begin = int(days.searchsorted(start))
    book = pf.empty()
    history = {2903: [], 1277: []}
    state = dict(days=0, matched=0, mark=1.0, mark_dd=0.0, worst=1.0, worst_dd=0.0)
    rows = []
    previous = None
    source = None
    for i in range(begin, len(days)):
        day = str(days[i])
        old = book
        sold = won = bought = 0
        gain = 0.0
        if previous:
            order = next(iter(previous["orders"]), None)
            holding = next(iter(old["positions"]), None)
            ticks = {}
            orders = []
            exits = []
            if order or holding:
                assert not (order and holding)
                assert source is not None and source < i
                code = str(d["symbols"][source])
                q = d["quotes"][source, i - source + 5]
                tick, orders, exits = quotes(q, day, code, order, holding, mode)
                ticks[code] = tick
            morning = dict(
                date=day, signal_day=previous["date"], decisions=orders, exits=exits
            )
            book, events = pf.settle(day, previous, morning, ticks)
            for e in events:
                if e["kind"] == "模型卖出":
                    assert (
                        holding["entry_day"] < day
                        and e["entry_day"] == holding["entry_day"]
                    )
                    gain = e["gain"]
                    history[int(holding["branch"])].append(gain)
                    sold = 1
                    won = int(gain > 1e-11)
                elif e["kind"] == "模型买入":
                    bought = 1
                if mode == "matched" and (holding or bought) and start == 20200101:
                    intraday(book, old, e, q, bars(code + "_" + day), state)
        planned = []
        frac = 0.0
        veto = False
        leg = int(d["legs"][i])
        if leg and not book["positions"]:
            f = d["quotes"][i, :6]
            px = f[:, 4] * f[:, 7]
            assert np.all(px > 0)
            ma = 100 * (px[-1] / px[:-1].mean() - 1)
            assert abs(ma - d["features"][i, 12]) < 0.0002
            veto = bool(leg == 2903 and policy.ma > 0 and ma < policy.ma)
            cap = policy.a_cap if leg == 2903 else policy.b_cap
            exit_terms = (
                [policy.a_hold, policy.a_trail, policy.a_profit, 0]
                if leg == 2903
                else [policy.b_hold, policy.b_trail, policy.b_profit, 0]
            )
            amount = portion(policy, history, leg)
            if production:
                production(
                    leg, d["features"][i], history, book, veto, cap, exit_terms, amount
                )
            if not veto:
                source = i
                frac = amount
                symbol = str(d["symbols"][i])
                planned.append(
                    dict(
                        code=symbol,
                        name=symbol,
                        branch=str(leg),
                        cap_bp=cap,
                        budget=pf.budget(book, 1, 0, round(10000 * amount)),
                        exit=exit_terms,
                        offer=[0, 0, 0, 0],
                    )
                )
        previous = dict(
            date=day,
            next_day=str(days[i + 1]) if i + 1 < len(days) else "",
            account=book,
            orders=planned,
            has_buy=bool(planned),
            has_sell=any(p["exit_reason"] for p in book["positions"]),
        )
        rows.append(
            dict(
                day=int(day),
                nav=book["nav"],
                cash=book["cash"],
                sold=sold,
                win=won,
                bought=bought,
                held=int(bool(book["positions"])),
                fraction=frac,
                gain=gain,
                order=int(bool(planned)),
                veto=int(veto),
            )
        )
    df = pd.DataFrame(rows).set_index("day")
    if mode in ("matched", "direct_only"):
        reference = replay(d, policy, start, mode=mode)
        np.testing.assert_allclose(df, reference[df.columns], atol=2e-10, rtol=0)
    return df, state


def main():
    assert (
        sha256((HERE / "sample" / "minute.npz").read_bytes()).hexdigest()
        == "f5a4e23c2b8c0f5439ca47c6c7ccef0ec96df5db64103a02c178b252f8fd3ae6"
    )
    data = read()
    records = []
    for name, p in shortlist().items():
        if name not in ("v3", "both", "risk1_ma", "risk2_ma", "discount_ma"):
            continue
        for mode in ("matched", "direct_only", "minute", "single"):
            df, state = run(data, p, mode)
            records.append(
                dict(
                    name=name,
                    mode=mode,
                    **metrics(df),
                    **(state if mode == "matched" else {}),
                )
            )
            print(
                name,
                mode,
                "%.1f%% %.2f%%" % (100 * records[-1]["gain"], 100 * records[-1]["dd"]),
                ""
                if mode != "matched"
                else (
                    state["matched"],
                    state["days"],
                    round(100 * state["worst_dd"], 2),
                ),
            )
    save("confirmation.csv", pd.DataFrame(records))


if __name__ == "__main__":
    main()
