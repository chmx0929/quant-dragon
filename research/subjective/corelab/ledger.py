"""以原价、持股数量和逐日因子独立记账。逐笔重算胜出者，不从快筛净值推导交易。"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .common import EXPIRY, NAMES


def tradable(p, t, j, buy, limit=0, custom_bp=None):
    """独立核对停牌、原始开盘、官方上限与参考昨收。拒绝等于委托上界的买入。"""
    op, up, down, ref = p.open[t, j], p.ceiling[t, j], p.floor[t, j], p.pre_close[t, j]
    if buy and not p.valid[t, j]:
        return "失资格", 0.0
    if p.delisted[t, j]:
        return "退市", 0.0
    if p.halted[t, j] or not np.isfinite(op):
        return "停牌或无开盘", 0.0
    if not 0 < down < up or (down == 0.01 and up in (99999.999, 999999.999)):
        return "无常规限价", 0.0
    if not (down - 1e-8 <= op <= up + 1e-8 and p.factor[t, j] > 0):
        return "原价或因子异常", 0.0
    if not buy:
        return ("开盘跌停", 0.0) if op <= down + 1e-8 else ("", op)
    cap = up
    if custom_bp is not None:
        cap = min(cap, math.floor(ref * custom_bp / 100 + 1e-8) / 100)
    elif limit:
        cap = min(cap, math.floor(ref * (102 if limit == 1 else 100) + 1e-8) / 100)
    return ("开盘未低于买入上限", cap) if op >= cap - 1e-8 else ("", cap)


def trigger(p, t, j, h, mode, indices, custom_days=None, bracket=None):
    """所有阈值针对可比的收盘价，盘中最高价不能触发尾盘决定。"""
    if not p.valid[t, j]:
        return "eligibility"
    if bracket is not None:
        take, loss, days = bracket
        if t - h["entry"] + 1 >= days:
            return "expiry"
        mark = p.close[t, j] * p.factor[t, j]
        basis = h["buy"] * h["factor"]
        if mark >= basis * (1 + take / 100) - 1e-10:
            return "target"
        return "stop" if mark <= basis * (1 - loss / 100) + 1e-10 else ""
    if custom_days is not None:
        return "expiry" if t - h["entry"] + 1 >= custom_days else ""
    duration = int(EXPIRY[mode])
    if duration and t - h["entry"] + 1 >= duration:
        return "expiry"
    close = p.close[t, j] * p.factor[t, j]
    price = h["buy"] * h["factor"]
    if mode == 6:
        last5 = p.close[t - 4 : t + 1, j] * p.factor[t - 4 : t + 1, j]
        if close < last5.mean() - 1e-10:
            return "ma5"
    if mode in (7, 14):
        target, stop = (1.07, 0.95) if mode == 7 else (1.15, 0.92)
        if close >= price * target - 1e-10:
            return "target"
        if close <= price * stop + 1e-10:
            return "stop"
    if mode == 13 and close <= h["peak"] * 0.92 + 1e-10:
        return "trailing"
    if mode in (15, 16):
        path = indices[h["signal"] : t + 1, h["group"]]
        target = 1.10 if mode == 15 else 1.15
        if np.isfinite(path).all() and path[-1] >= path[0] * target - 1e-12:
            return "sector"
    return ""


def replay(
    p,
    indices,
    book,
    rule,
    bounds,
    *,
    skip_codes=(),
    skip_dates=(),
    delay=0,
    no_reserve=False,
    group_cap=True,
    gates=None,
    custom_bp=None,
    custom_days=None,
    bracket=None,
    wave=None,
):
    """交易未成则登记委托及原因。不预支卖款。可选压力试验不改变选参规则。"""
    left, right, _ = bounds
    cap = int(rule["slots"])
    market = rule["market"]
    mode = rule["exit"]
    market_gates = p.gates if gates is None else gates
    cash = 1.0
    held = {}
    bought = set()
    retired = {}
    orders = []
    trades = []
    paths = []
    issues = []
    plans = []
    prev = 1.0

    def booking(j, h, t, value, reason):
        cost = h["spent"]
        trades.append(
            {
                **h,
                "stock": j,
                "exit": t if reason != "mark" else -1,
                "asof": t,
                "age": t - h["entry"],
                "reason": reason,
                "value": value,
                "profit": value - cost,
                "ret": 100 * (value / cost - 1),
            }
        )

    for d in range(left, right):
        exits = entries = miss = retry = 0
        for j, h in list(held.items()):
            if p.delisted[d, j]:
                value = 0.0
                reason = "writeoff"
            elif h["pending"]:
                failure, price = tradable(p, d, j, False)
                if failure:
                    retry += 1
                    issues.append((d, j, "卖", failure))
                    continue
                value = price * h["quantity"] * (p.factor[d, j] / h["factor"])
                reason = h["pending"]
            else:
                continue
            booking(j, h, d, value, reason)
            retired[j] = d
            cash += value
            exits += 1
            del held[j]
        for rid, budget in orders:
            sig, j, g = map(int, book[rid, :3])
            if d != sig + 1 + delay:
                raise AssertionError("计划与执行日期错位")
            failure, ceiling = tradable(p, d, j, True, rule["limit"], custom_bp)
            if failure:
                issues.append((d, j, "买", failure))
                miss += 1
                continue
            op = p.open[d, j]
            qty = budget / (op if no_reserve else ceiling)
            if j in held or (group_cap and g in {x["group"] for x in held.values()}):
                raise AssertionError("重仓或同题冲突")
            cash -= qty * op
            held[j] = dict(
                candidate=rid,
                group=g,
                signal=sig,
                entry=d,
                quantity=qty,
                spent=qty * op,
                buy=op,
                factor=p.factor[d, j],
                peak=op * p.factor[d, j],
                mark=op * qty,
                nav_before=prev,
                exit_signal=-1,
                pending="",
            )
            bought.add(j)
            entries += 1
        if cash < -1e-8 or len(held) > cap:
            raise AssertionError("持仓或现金约束错误")
        for j, h in held.items():
            if np.isfinite(p.close[d, j]):
                h["mark"] = p.close[d, j] * h["quantity"] * p.factor[d, j] / h["factor"]
                h["peak"] = max(h["peak"], p.close[d, j] * p.factor[d, j])
            if not h["pending"]:
                h["pending"] = trigger(p, d, j, h, mode, indices, custom_days, bracket)
                # 仅供等待下一轮行情的事后对照。即便过了上限才出现，也不能追溯触发。
                if wave is not None and wave[d, h["group"]] and not h["pending"]:
                    h["pending"] = "wave"
                if h["pending"]:
                    h["exit_signal"] = d
        orders = []
        free = cap - len(held)
        if (
            free
            and cash > 1e-12
            and d + 1 < right
            and d + 1 not in skip_dates
            and d - delay >= left
            and market_gates[market, d - delay]
            and rule["day"] in (0, p.weekday[d - delay])
        ):
            used = {x["group"] for x in held.values()}
            visited = set()
            a, b = np.searchsorted(book[:, 0], [d - delay, d - delay + 1])
            for rid in range(a, b):
                _, j, g = map(int, book[rid, :3])
                if j in visited:
                    continue
                visited.add(j)
                if j in skip_codes or j in held or (group_cap and g in used):
                    continue
                if rule["cool"] == 2 and j in bought:
                    continue
                if rule["cool"] == 1 and d < retired.get(j, -999) + 20:
                    continue
                if delay and not p.valid[d, j]:
                    continue
                orders.append((rid, cash / free))
                plans.append((d, d + 1, rid, j, g, cash / free))
                used.add(g)
                if len(orders) == free:
                    break
        valuation = sum(h["mark"] for h in held.values())
        prev = valuation + cash
        paths.append(
            (
                prev,
                cash,
                len(held),
                len(orders),
                sum(bool(h["pending"]) for h in held.values()),
                entries,
                exits,
                valuation,
                miss,
                retry,
            )
        )
    for j, h in held.items():
        booking(j, h, right - 1, h["mark"], "mark")
    trades.sort(key=lambda h: (h["entry"], h["candidate"]))
    if abs(1 + sum(h["profit"] for h in trades) - prev) > 1e-8:
        raise ValueError("持仓与净值不平")
    return np.asarray(paths, float), trades, plans, issues


def translated(p, book, claims, meta, trades):
    rec = []
    for h in trades:
        sig, j, g, ev, age, bits, repeated, cid = map(int, book[h["candidate"]])
        c = claims[cid]
        rec.append(
            dict(
                code=p.codes[j],
                sector=meta["groups"][g][0],
                name=meta["groups"][g][1],
                role="+".join(v for k, v in enumerate(NAMES) if bits & (1 << k)),
                wave_start=p.days[c[2]],
                wave_end=p.days[c[3]],
                confirmed=p.days[c[4]],
                age_at_signal=age,
                repeat=repeated,
                signal=p.days[sig],
                entry=p.days[h["entry"]],
                open=h["buy"],
                factor=h["factor"],
                quantity=h["quantity"],
                spent=h["spent"],
                prior_nav=h["nav_before"],
                exit_signal=p.days[h["exit_signal"]] if h["exit_signal"] >= 0 else "",
                exit=p.days[h["exit"]] if h["exit"] >= 0 else "",
                asof=p.days[h["asof"]],
                reason=h["reason"],
                pending=h["pending"] if h["reason"] == "mark" else "",
                days=h["age"],
                value=h["value"],
                ret=h["ret"],
                pnl=h["profit"],
            )
        )
    return pd.DataFrame(rec)
