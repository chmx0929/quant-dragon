"""主观研究单仓模拟。收盘信号只排到下一交易日，买入受阻取消，卖出受阻保留。"""

from collections import Counter, defaultdict
from decimal import Decimal
from math import isclose

from config.fees import buy_cash, sell_cash
from engine.v7_execution import high_open_cutoff
from engine.v7_universe import eligible, stock_name

from .rules import OPS, metric, price, validate


def passes(value, op, threshold):
    """避免 5% 等恰在边界的条件因浮点误差误判。"""
    if value is None:
        return False
    if isclose(value, threshold, abs_tol=1e-10, rel_tol=1e-12):
        value = threshold
    return OPS[op](value, threshold)


def choose(spec, market, i, manual, skipped):
    d = market.days[i]
    if "signals" in spec:
        pool = manual[d]
    else:
        codes = spec["codes"]
        pool = ({"code": c} for c in (market.raw[d] if codes == "all" else codes))
    rank, order = spec.get("rank", ["amount_yi", "desc"])
    best = None
    candidates = 0
    for s in pool:
        c = s["code"]
        if not eligible(market.master, c, d):
            skipped["signal_ineligible"] += 1
            continue
        quote = market.raw[d].get(c, {})
        if not market.adjusted(d, c, quote.get("close")) or not price(quote.get("amount")):
            skipped["signal_incomplete"] += 1
            continue
        observed = {}
        for field, op, threshold in spec.get("entry_all", []):
            observed[field] = metric(field, market, i, c)
            if not passes(observed[field], op, threshold):
                skipped["entry_missing" if observed[field] is None else "entry_filtered"] += 1
                break
        else:
            candidates += 1
            if "signals" in spec:
                key = (candidates, c)
            else:
                value = metric(rank, market, i, c)
                if value is None:
                    skipped["rank_missing"] += 1
                    candidates -= 1
                    continue
                observed[rank] = value
                key = (-value if order == "desc" else value, c)
            if best is None or key < best[0]:
                best = key, dict(s, date=d, values=observed, name=stock_name(market.master, c, d))
    return dict(best[1], candidates=candidates) if best else None


def reserve(spec, market, day, c, cash):
    """集合竞价前确定限价与整手股数。只使用盘前已知的参考价和官方边界。"""
    if not eligible(market.master, c, day):
        return None, "entry_ineligible"
    if market.suspended(day, c):
        return None, "suspended"
    bounds = market.price_limits(day, c)
    if not bounds:
        return None, "no_limits"
    upper, lower = bounds
    first_blocked = Decimal(str(upper))
    if "max_gap_pct" in spec:
        ref = market.raw[day].get(c, {}).get("pre_close")
        if not price(ref):
            return None, "gap_or_reference"
        first_blocked = min(first_blocked, high_open_cutoff(ref, spec["max_gap_pct"]))
    cap = float(first_blocked - Decimal("0.01"))
    if cap < lower:
        return None, "gap_or_reference"
    # 费用含最低佣金，按含费实际支出的单调性找能买下的最多整手数。
    low, high = 0, int(cash / (cap * 100))
    while low < high:
        lots = (low + high + 1) // 2
        if buy_cash(cap * (lots * 100), c) <= cash:
            low = lots
        else:
            high = lots - 1
    shares = low * 100
    if not shares:
        return None, "cash"
    return dict(limit_price=cap, shares=shares, reserved_cash=buy_cash(cap * shares, c)), "reserved"


def buy(spec, market, i, signal, cash):
    day, c = market.days[i], signal["code"]
    plan, status = reserve(spec, market, day, c, cash)
    if not plan:
        return None, status, None
    px, status = market.fill(day, c, "buy")
    if px is None:
        return None, status, plan
    if px > plan["limit_price"]:
        return None, "gap_or_reference", plan
    shares = plan["shares"]
    adj = market.adjusted(day, c, px)
    return dict(code=c, signal=signal, entry=day, price=px, shares=shares, entry_adj=adj,
                peak_adj=adj, marked_adj=adj, paid=buy_cash(px * shares, c),
                pending_exit=None), "filled", plan


def value(position, adj):
    """原始买入本金按累计复权因子的比值变动，分红送转使用等效持仓估值。"""
    return position["shares"] * position["price"] * adj / position["entry_adj"]


def close_position(spec, market, i, pos, skipped):
    d, c = market.days[i], pos["code"]
    mark = market.adjusted(d, c, market.raw[d].get(c, {}).get("close"))
    if mark:
        pos["marked_adj"] = mark
        pos["peak_adj"] = max(pos["peak_adj"], mark)
    else:
        skipped["carried_mark"] += 1
    pos["bars"] = pos.get("bars", 0) + 1
    if pos["pending_exit"]:
        return
    reasons = []
    if not eligible(market.master, c, d):
        reasons.append("ineligible")
    if pos["signal"].get("exit_date") == d:
        reasons.append("manual")
    if pos["bars"] >= spec["hold_days"]:
        reasons.append("expiry")
    observed = {}
    for field, op, threshold in spec.get("exit_any", []):
        observed[field] = metric(field, market, i, c, pos)
        if observed[field] is None:
            skipped["exit_missing"] += 1
        elif passes(observed[field], op, threshold):
            reasons.append([field, op, threshold])
    if reasons:
        pos["pending_exit"] = {"date": d, "reasons": reasons, "values": observed}


def stats(curve, trades, starting):
    if not curve:
        raise ValueError("该时段没有交易日，请检查日期")
    peak = starting
    drawdown = 0.0
    for row in curve:
        peak = max(peak, row["equity"])
        drawdown = max(drawdown, 1 - row["equity"] / peak)
    closed = [t["net_pct"] for t in trades if curve[0]["date"] <= t["exit"] <= curve[-1]["date"]]
    wins = sum(v > 0 for v in closed)
    return dict(start=curve[0]["date"], end=curve[-1]["date"], closed=len(closed), wins=wins,
                win_pct=100 * wins / len(closed) if closed else None,
                mean_pct=sum(closed) / len(closed) if closed else None,
                net_pct=100 * (curve[-1]["equity"] / starting - 1), dd_pct=100 * drawdown)


def simulate(spec, market):
    validate(spec)
    manual = defaultdict(list)
    for s in spec.get("signals", []):
        if s["date"] not in market.days or s.get("exit_date", s["date"]) not in market.days:
            raise ValueError(f"手选信号须为交易日，收到 {s}")
        manual[s["date"]].append(s)
    capital = cash = spec.get("capital", 40000)
    pos = pending = None
    curve, trades, orders = [], [], []
    skipped = Counter()
    for i, d in enumerate(market.days):
        if not spec["start"] <= d <= spec["end"]:
            continue
        # 一个开盘只处理前一收盘留下的单一方向。卖出释放资金后最快当天收盘产生新买信号。
        if pos and pos["pending_exit"] and d > pos["entry"]:
            c = pos["code"]
            px, status = market.fill(d, c, "sell")
            orders.append(dict(date=d, code=c, side="sell", status=status, signal=pos["pending_exit"]))
            if px is None:
                skipped["sell_" + status] += 1
            else:
                received = sell_cash(value(pos, market.adjusted(d, c, px)), c)
                trades.append(dict(**pos, exit=d, exit_price=px, received=received,
                                   net_pct=100 * (received / pos["paid"] - 1)))
                cash += received
                pos = None
        elif pending:
            pos, status, plan = buy(spec, market, i, pending, cash)
            orders.append(dict(date=d, code=pending["code"], side="buy", status=status,
                               signal=pending, reservation=plan))
            if pos:
                cash -= pos["paid"]
            else:
                skipped["buy_" + status] += 1
            pending = None

        if pos:
            close_position(spec, market, i, pos, skipped)
            if manual.get(d):
                skipped["occupied"] += len(manual[d])
        else:
            pending = choose(spec, market, i, manual, skipped)
        equity = cash + (value(pos, pos["marked_adj"]) if pos else 0)
        curve.append(dict(date=d, cash=cash, equity=equity, code=pos["code"] if pos else None))

    periods = {"all": stats(curve, trades, capital)}
    if "split" in spec:
        first = [bar for bar in curve if bar["date"] < spec["split"]]
        periods["early"] = stats(first, trades, capital)
        periods["late"] = stats(curve[len(first):], trades, first[-1]["equity"])
    return dict(idea=spec, periods=periods, counters=dict(skipped), trades=trades,
                orders=orders, daily=curve, open_position=pos, pending_buy=pending,
                master_through=market.master["through"], sources=market.sources)
