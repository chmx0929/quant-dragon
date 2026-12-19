"""预留现金的限价计划簿。

指令来自前一交易日的收盘计划。晨间只能确认价格、拦截新买，不能重排。
本模块只登记模型成交，不发委托，不依赖研究缓存。
"""

from __future__ import annotations

import math

from config import a21337 as cfg
from .provider import check

EPS = 1.0e-11


def fen(price, field="价格"):
    value = float(price) * 100
    check(
        math.isfinite(value) and value > 0 and abs(value - round(value)) < 1.0e-4,
        field + " 不是有效分报价",
    )
    return int(round(value))


def limit_price(reference, lower, upper, cap_bp):
    """按日参考价计算严格低于阈值的最高整数分，封顶到涨停价下一分。"""
    check(
        all(type(i) is int for i in (reference, lower, upper, cap_bp)),
        "限价必须以整数分和基点表示",
    )
    check(
        0 < lower < reference < upper < 9999900 and -10000 < cap_bp < 10000,
        "参考价或涨跌停范围异常",
    )
    value = min(upper - 1, (reference * (10000 + cap_bp) - 1) // 10000)
    check(value >= lower, "拟挂限价低于当日下限")
    return value


def offer_price(pos, reference, lower, upper):
    """只使用当日盘前参考价、昨日已封存的持仓成本和盯市值，向上取整到分。"""
    check(0 < lower < reference < upper < 9999900, "卖出参考价或价格边界异常")
    mode, offset, wait, step = pos.get("offer", (0, 0, 0, 0))
    n = pos.get("failed_exits", 0)
    check(
        mode in (0, 1, 2) and n >= 0 and wait >= 0 and step >= 0,
        "卖出参数或待卖天数非法",
    )
    if mode == 0 or n >= wait:
        return lower
    ratio = pos["cost"] / pos["mark"] if mode == 2 else 1.0
    price = reference * ratio * (10000 + offset - n * step) / 10000
    return int(min(upper - 1, max(lower, math.ceil(price - 1.0e-8))))


def empty():
    return dict(
        cash=1.0,
        nav=1.0,
        high=1.0,
        drawdown=0.0,
        max_drawdown=0.0,
        closed=0,
        won=0,
        positions=[],
    )


def validate(book):
    codes = set()
    check(
        math.isfinite(book["nav"])
        and book["nav"] > 0
        and book["high"] >= book["nav"] > 0
        and -EPS <= book["cash"] <= book["nav"] + EPS
        and 0 <= book["won"] <= book["closed"],
        "模型账户无效",
    )
    check(
        math.isfinite(book["high"])
        and 0 <= book["drawdown"] <= book["max_drawdown"] <= 1
        and math.isclose(1 - book["nav"] / book["high"], book["drawdown"], abs_tol=EPS)
        and type(book["closed"]) is int
        and type(book["won"]) is int,
        "账户高点、回撤或笔数异常",
    )
    value = book["cash"]
    for pos in book["positions"]:
        code = pos["code"]
        check(code and code not in codes, "重复持仓")
        codes.add(code)
        check(
            pos["units"] > 0
            and pos["cost"] > 0
            and pos["peak"] >= pos["mark"] > 0
            and type(pos["days"]) is int
            and pos["days"] >= 1
            and type(pos["failed_exits"]) is int
            and pos["signal"] < pos["entry_day"],
            "持仓成本、数量或持有日异常",
        )
        check(bool(pos["exit_reason"]) == bool(pos["trigger"]), "退出标志与日期不一致")
        check(
            math.isfinite(pos["peak"])
            and math.isfinite(pos["cost"])
            and math.isfinite(pos["entry"])
            and pos["entry"] > 0
            and math.isfinite(pos["latest"])
            and pos["latest"] > 0
            and math.isfinite(pos["reserved"])
            and 0 < pos["used"] <= pos["reserved"] + EPS
            and math.isclose(
                pos["cost"] * pos["units"], pos["used"], rel_tol=EPS, abs_tol=EPS
            )
            and math.isclose(
                pos["return"], pos["mark"] / pos["cost"] - 1, rel_tol=EPS, abs_tol=EPS
            )
            and 0 <= pos["failed_exits"] < pos["days"],
            "仓位估值、成本或延卖天数不一致",
        )
        value += pos["mark"] * pos["units"]
    check(
        math.isclose(value, book["nav"], rel_tol=2.0e-11, abs_tol=2.0e-11),
        "现金与逐笔市值不能还原收盘净值",
    )
    return codes


def budget(book, slots, slices, fraction=10000):
    """返回每个预定名额的额度。分批模式也只使用信号日收盘已经可用的现金。"""
    check(slots > 0 and slices >= 0 and 0 <= fraction <= 10000, "分仓参数非法")
    if not slices and book["positions"]:
        return 0.0
    target = book["nav"] * fraction / 10000
    held = book["nav"] - book["cash"]
    deploy = min(book["cash"], target / max(slices, 1), max(0.0, target - held))
    return deploy / slots if deploy > max(1.0e-12, book["nav"] * 0.0001) else 0.0


def trigger(pos):
    hold, trail, take, stop = pos["exit"]
    px = pos["mark"]
    if pos["days"] >= hold:
        return "持有到期"
    if trail > 0 and px <= pos["peak"] * (1 - trail / 100 + EPS):
        return "收盘回撤"
    if take > 0 and px >= pos["cost"] * (1 + take / 100 - EPS):
        return "收盘止盈"
    if stop > 0 and px <= pos["cost"] * (1 - stop / 100 + EPS):
        return "收盘止损"
    return ""


def marked(pos, day, tick):
    p = pos.copy()
    p["days"] += 1
    p["stale"] = not tick["traded"]
    if tick["traded"]:
        p["latest"] = tick["close"] / 100
        p["mark"] = p["latest"] * tick["factor"]
        p["peak"] = max(p["peak"], p["mark"])
    check(p.get("mark", 0) > 0, "持仓缺少估值")
    p["return"] = p["mark"] / p["cost"] - 1
    if not p["exit_reason"]:
        p["exit_reason"] = trigger(p)
        if p["exit_reason"]:
            p["trigger"] = day
    return p


def quote(row):
    """输入原始股价。停牌沿用既有估值，缺少关键字段必须转人工核验。"""
    halted = bool(row.halted)
    if not math.isfinite(float(row.open)):
        check(halted and not math.isfinite(float(row.close)), "持仓证券未解释缺价")
        return dict(traded=False, halted=True, st=bool(row.st))
    factor = float(row.adj_factor)
    check(math.isfinite(factor) and factor > 0, "复权因子异常")
    tick = {
        key: fen(getattr(row, key), key)
        for key in (
            "open",
            "high",
            "low",
            "close",
            "pre_close",
            "up_limit",
            "down_limit",
        )
    }
    check(
        tick["low"]
        <= min(tick["open"], tick["close"])
        <= max(tick["open"], tick["close"])
        <= tick["high"],
        "证券开高低收不一致",
    )
    # 数据源偶有把恢复上市首日套用普通限幅的情况。不能据此推定穿价或延卖。
    lower, upper = tick["down_limit"], tick["up_limit"]
    if 0 < lower < upper < 9999900:
        check(
            lower < tick["pre_close"] < upper
            and lower <= tick["low"] <= tick["high"] <= upper,
            "委托或持仓证券价格超出标记的涨跌停范围，须核对交易状态",
        )
    tick.update(
        traded=True, halted=halted, st=bool(row.st), factor=factor, auction=False
    )
    return tick


def bounded(t):
    return (
        t["traded"]
        and not t["halted"]
        and 0 < t["down_limit"] < t["up_limit"] < 9999900
        and t["down_limit"] <= t["open"] <= t["up_limit"]
    )


def fill_basis(event):
    """按实际穿价和估价路径分类。auction 仅说明当日有开盘证明，不能证明委托开盘成交。"""
    check(event["kind"] in ("模型买入", "模型卖出"), "只核对已成交的模型事件")
    buy = event["kind"] == "模型买入"
    op, limit, price = (fen(event[k], k) for k in ("opening", "limit", "price"))
    extreme = fen(event["low" if buy else "high"])
    crossed = op < limit if buy else op > limit
    verified = event["auction"]
    check(
        type(verified) is bool
        and event["verify"] == (crossed and not verified)
        and (
            extreme < limit and extreme <= op
            if buy
            else extreme > limit and extreme >= op
        ),
        "模型成交没有严格穿价或开盘证据标志矛盾",
    )
    if event["verify"]:
        check(min(op, limit) <= price <= max(op, limit), "日线估价超出开盘和委托价区间")
        return "日线不利估价"
    check(price == (op if crossed else limit), "模型成交价与开盘或日内穿价规则不符")
    return "开盘竞价" if crossed else "日线穿价"


def purchase(day, signal, order, decision, tick):
    """日内严格穿过买入价才确认模型成交。触价或一字封单需人工核对。"""
    code = order["code"]
    event = dict(day=day, code=code, signal=signal, kind="取消", budget=order["budget"])
    if not decision or not decision["approved"]:
        return (
            None,
            {
                **event,
                "verify": decision is None,
                "why": "无有效晨核" if not decision else "、".join(decision["reasons"]),
            },
            0.0,
        )
    check(decision["code"] == code, "晨核代码不匹配")
    check(tick is not None, "已批准的计划缺少日行情")
    if not tick["traded"]:
        return None, {**event, "why": "停牌无成交"}, 0.0
    check(bounded(tick) and not tick["st"], "晨核与收盘证券状态不一致，先核对成交")
    ref, lower, upper = tick["pre_close"], tick["down_limit"], tick["up_limit"]
    bid = limit_price(ref, lower, upper, order["cap_bp"])
    check(
        (
            decision["limit_fen"],
            decision["reference_fen"],
            decision["floor_fen"],
            decision["ceiling_fen"],
        )
        == (bid, ref, lower, upper),
        "晨核与收盘价格边界不同，先核对实际委托",
    )
    event.update(limit=bid / 100, opening=tick["open"] / 100, low=tick["low"] / 100)
    if tick["low"] >= bid:
        contact = tick["low"] == bid
        return (
            None,
            {
                **event,
                "kind": "仅触价" if contact else "未成交",
                "verify": contact,
                "why": "仅触价，模型未计成交，核对本人委托"
                if contact
                else "全天未达买入限价",
            },
            0.0,
        )
    unverified = not tick.get("auction", False) and tick["open"] < bid
    paid = min(tick["high"] if unverified else tick["open"], bid)
    cost = paid * 0.01 * tick["factor"]
    amount = order["budget"] * paid / bid
    p = dict(
        code=code,
        name=order["name"],
        signal=signal,
        entry_day=day,
        entry=paid / 100,
        failed_exits=0,
        offer=order.get("offer", [0, 0, 0, 0]),
        branch=order["branch"],
        exit=order["exit"],
        cost=cost,
        peak=cost,
        days=0,
        units=amount / cost,
        reserved=order["budget"],
        used=amount,
        trigger="",
        exit_reason="",
    )
    why = (
        "无开盘成交证明，买价按区间上界估计"
        if unverified
        else "竞价低于限价"
        if paid < bid
        else "日内穿价"
    )
    event.update(
        kind="模型买入",
        price=paid / 100,
        used=amount,
        why=why,
        verify=unverified,
        auction=tick.get("auction", False),
    )
    return marked(p, day, tick), event, amount


def sale(day, pos, tick, instruction=None):
    """买入日不能卖。跌停封死、停牌或报价不合法时，原卖出指令保持待执行。"""
    check(pos["entry_day"] < day and pos["days"] > 0, "当日买入不可当日卖出")
    event = dict(
        day=day, code=pos["code"], entry_day=pos["entry_day"], days=pos["days"]
    )
    if not pos["exit_reason"]:
        return marked(pos, day, tick), {**event, "kind": "持有"}, 0.0
    check(pos["entry_day"] <= pos["trigger"] < day, "退出触发日违反 T+1")
    event.update(signal=pos["trigger"], why=pos["exit_reason"])
    why = "停牌、封死跌停或无可执行报价"
    # 没有盘前确认时，收盘不能用日线倒造一笔早晨的限价委托。
    if not instruction or not instruction["submit"]:
        why = (
            instruction.get("note", "盘前无法确认卖价")
            if instruction
            else "缺少晨核卖出凭据，人工核对"
        )
    elif bounded(tick):
        floor = tick["down_limit"]
        ask = offer_price(pos, tick["pre_close"], floor, tick["up_limit"])
        check(
            (
                instruction["code"],
                instruction["entry_day"],
                instruction["reference_fen"],
                instruction["floor_fen"],
                instruction["ceiling_fen"],
                instruction["limit_fen"],
            )
            == (
                pos["code"],
                pos["entry_day"],
                tick["pre_close"],
                floor,
                tick["up_limit"],
                ask,
            ),
            "晨核卖价或价格边界和收盘不一致，需核对实际委托",
        )
        price = tick["open"]
        event.update(limit=ask / 100, opening=price / 100, high=tick["high"] / 100)
        # 严格穿价。按预先提交的限价核对成交，收盘才判断是否继续待卖。
        if tick["high"] > ask and (price > floor or not tick["st"]):
            unverified = not tick.get("auction", False) and price > ask
            filled = max(tick["low"] if unverified else price, ask)
            adj = filled * 0.01 * tick["factor"]
            pnl = adj / pos["cost"] - 1
            if unverified:
                event["why"] += "，无开盘成交证明，卖价按区间下界估计"
            event.update(
                kind="模型卖出",
                price=filled / 100,
                gain=pnl,
                reopened=price == floor,
                verify=unverified,
                auction=tick.get("auction", False),
            )
            return None, event, adj * pos["units"]
        if ask > floor:
            why = (
                "仅触及卖价，核对本人委托"
                if tick["high"] == ask
                else "全天未穿过卖出限价"
            )
    event.update(kind="延卖", why=why, verify=True)
    delayed = marked(pos, day, tick)
    delayed["failed_exits"] = pos.get("failed_exits", 0) + 1
    return delayed, event, 0.0


def settle(day, last, morning, ticks):
    """按固定委托和实际日线结算。先扣昨日预留订单，再记录卖款，不能用卖款扩大同场买入。"""
    check(last["date"] < day == last["next_day"], "交易日期与计划不符")
    book = last.get("account")
    if book is None:
        check(
            last["date"] == cfg.ORIGIN
            and last.get("sha256") == cfg.ORIGIN_SHA
            and not last.get("has_buy")
            and not last.get("has_sell")
            and not last.get("position"),
            "缺少前序模型账户",
        )
        book = empty()
    owned = validate(book)
    pending = last.get("orders", [])
    planned = [p["code"] for p in pending]
    check(
        len(planned) == len(set(planned)) and not owned.intersection(planned),
        "重复计划或持仓重复买入",
    )
    check(
        bool(pending) == last["has_buy"]
        and last["has_sell"] == any(p["exit_reason"] for p in book["positions"]),
        "计划标志和订单不符",
    )
    check(
        all(o["budget"] > 0 for o in pending)
        and sum(o["budget"] for o in pending) <= book["cash"] + EPS,
        "新买预算超过前收盘现金",
    )
    decisions = {}
    exits = {}
    due = [p["code"] for p in book["positions"] if p["exit_reason"]]
    if morning is not None:
        check(
            morning["signal_day"] == last["date"] and morning["date"] == day,
            "晨核日期与计划不符",
        )
        check(
            [d["code"] for d in morning["decisions"]] == planned, "晨核改变候选或顺序"
        )
        decisions = {d["code"]: d for d in morning["decisions"]}
        instructions = morning.get("exits", [])
        check([item["code"] for item in instructions] == due, "晨核改变待卖名单或顺序")
        exits = {item["code"]: item for item in instructions}
    result = book.copy()
    events = []
    additions = []
    carried = []
    for order in pending:
        code = order["code"]
        decision = decisions.get(code)
        pos, event, amount = purchase(
            day, last["date"], order, decision, ticks.get(code)
        )
        result["cash"] -= amount
        if pos:
            additions.append(pos)
        events.append(event)
    check(result["cash"] >= -EPS, "买入透支，不能用同日卖款补足")
    for p in book["positions"]:
        pos, event, amount = sale(day, p, ticks[p["code"]], exits.get(p["code"]))
        result["cash"] += amount
        if pos:
            carried.append(pos)
        else:
            result["closed"] += 1
            result["won"] += int(event["gain"] > EPS)
        events.append(event)
    result["cash"] = max(0.0, result["cash"])
    result["positions"] = carried + additions
    result["nav"] = result["cash"] + sum(
        p["mark"] * p["units"] for p in result["positions"]
    )
    result["high"] = max(result["high"], result["nav"])
    result["drawdown"] = 1 - result["nav"] / result["high"]
    result["max_drawdown"] = max(result["max_drawdown"], result["drawdown"])
    validate(result)
    return result, events


def reconcile(day, last, morning, raw, matched=()):
    codes = {p["code"] for p in last.get("account", {}).get("positions", [])}
    if morning:
        codes.update(d["code"] for d in morning["decisions"] if d["approved"])
    ticks = {}
    for code in codes:
        check(
            code in raw.index, code + " 缺行情，需先核查停牌、退市、证券变更或实际成交"
        )
        ticks[code] = quote(raw.loc[code])
        ticks[code]["auction"] = code in matched
    return settle(day, last, morning, ticks)
