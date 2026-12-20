"""双侧现金账。每侧一次买入可分批卖出，同信号两侧全部清仓才计组合胜负。"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
from math import isclose, isfinite

from config import a21337_gh45 as cfg
from .. import portfolio as pf
from ..provider import check
from . import exits


def empty():
    def wallet():
        return dict(
            cash=0.5, history={str(k): [] for k in cfg.base.BRANCHES}, closed=0, won=0
        )

    return dict(
        cash=1.0,
        nav=1.0,
        high=1.0,
        drawdown=0.0,
        max_drawdown=0.0,
        closed=0,
        won=0,
        wallets={w: wallet() for w in cfg.SIDES},
        positions=[],
        open_groups={},
    )


def same(a, b):
    return isclose(a, b, rel_tol=cfg.EPS, abs_tol=cfg.EPS)


def remaining(p):
    return sum(x["pct"] for x in p["pieces"]) / 100


def value(p):
    return remaining(p) * p["units"] * p["mark"]


def validate(book, day):
    wallets, positions = book["wallets"], book["positions"]
    check(
        set(wallets) == set(cfg.SIDES)
        and len({p["wallet"] for p in positions}) == len(positions) <= 2,
        "GH45 双侧仓位缺失或重复",
    )
    for w, side in wallets.items():
        h = side["history"]
        check(
            0 <= side["cash"] < float("inf")
            and set(h) == {str(k) for k in cfg.base.BRANCHES}
            and 0 <= side["won"] <= side["closed"],
            "现金或分侧已平仓记录异常",
        )
        for rows in h.values():
            dates = [date for date, _ in rows]
            check(
                dates == sorted(set(dates))
                and len(rows) <= cfg.WINDOW
                and all(
                    cfg.EFFECTIVE <= date <= day and r > -1 and isfinite(r)
                    for date, r in rows
                ),
                "分侧历史缺失或时序异常",
            )
        saved = sum(len(rows) for rows in h.values())
        check(
            min(side["closed"], cfg.WINDOW) <= saved <= side["closed"],
            "平仓笔数与分侧历史不符",
        )
    seen = {}
    for p in positions:
        w = p["wallet"]
        t = asdict(cfg.TERMS[w][p["side"]])
        check(
            p["terms"] == t
            and p["branch"] == cfg.base.BRANCHES[p["side"]].name
            and cfg.FIRST_RUN <= p["signal"] < p["entry_day"] <= day
            and p["days"] >= 1
            and p["entry_day"] >= cfg.EFFECTIVE
            and 0 <= p["approved_extra"] <= t["extra"],
            "持仓分支或日期异常",
        )
        check(
            p["used"] > 0
            and same(p["cost"] * p["units"], p["used"])
            and p["received"] >= 0
            and p["a0"] >= 0
            and 0 < remaining(p) <= 1
            and (remaining(p) == 1) == (p["received"] == 0),
            "持仓成本或余量异常",
        )
        exits.strength(p)
        original = {x["part"]: x["pct"] for x in exits.pieces(t["style"])}
        check(
            len(set(x["part"] for x in p["pieces"])) == len(p["pieces"]), "分批标识重复"
        )
        for x in p["pieces"]:
            check(
                x["pct"] == original.get(x["part"])
                and x["waited"] >= 0
                and x["lift_bp"] in (0, t["lift"]),
                "卖出比例、时钟或提价异常",
            )
            if x["trigger"]:
                check(
                    p["entry_day"] <= x["trigger"] <= day
                    and x["trigger"] < x["due"]
                    and x["reason"]
                    and (x["waited"] == 0) == (x["due"] > day),
                    "卖出触发日或首次应卖日错误",
                )
            else:
                check(
                    not any(x[k] for k in ("reason", "due", "lift_bp", "waited")),
                    "未触发份额出现卖单",
                )
        signal = p["signal"]
        seen.setdefault(signal, p["code"])
        check(
            seen[signal] == p["code"]
            and all(q["signal"] == signal or q["code"] != p["code"] for q in positions),
            "跨信号重复持股或同信号不同股",
        )
    groups = book["open_groups"]
    check(
        set(groups) == set(seen)
        and all(
            groups[k]["code"] == c
            and groups[k]["cost"] > 0
            and groups[k]["release"] >= 0
            for k, c in seen.items()
        ),
        "合并成交账与持仓不符",
    )
    cash = sum(a["cash"] for a in wallets.values())
    nav = cash + sum(value(p) for p in positions)
    check(
        nav > 0
        and same(cash, book["cash"])
        and same(nav, book["nav"])
        and 1 <= book["high"] >= nav - cfg.EPS
        and same(book["drawdown"], 1 - nav / book["high"])
        and 0 <= book["drawdown"] <= book["max_drawdown"] <= 1
        and 0 <= book["won"] <= book["closed"],
        "现金、持仓与组合净值或胜负不符",
    )


def validate_orders(plan):
    day = plan["date"]
    book = plan["account"]
    validate(book, day)
    orders = plan["orders"]
    held = {p["wallet"] for p in book["positions"]}
    owned = {p["code"] for p in book["positions"]}
    check(
        len({o["wallet"] for o in orders}) == len(orders) <= 2
        and bool(orders) == plan["has_buy"]
        and any(x["trigger"] for p in book["positions"] for x in p["pieces"])
        == plan["has_sell"],
        "买单重复或账户与买卖标记不一致",
    )
    for order in orders:
        w = order["wallet"]
        t = cfg.TERMS[w][plan["side"]]
        available = book["wallets"][w]["cash"]
        check(
            w not in held
            and order["code"] == plan["code"] == plan["signal"]["code"]
            and order["code"] not in owned
            and order["side"] == plan["side"]
            and order["branch"] == plan["branch"]
            and order["terms"] == asdict(t)
            and day == order["signal"]
            and order["cap_bp"] == -t.discount
            and cfg.MIN_BP <= order["bp"] <= cfg.MAX_BP
            and 0 < order["budget"] <= available
            and same(order["budget"], available * order["bp"] / 10000),
            "买单与首名、原分支或分侧可用现金不符",
        )


def acquire(order, day, px, factor, bid):
    amount = order["budget"] * px / bid
    cost = px * 0.01 * factor
    return dict(
        **{
            k: order[k]
            for k in (
                "wallet",
                "code",
                "name",
                "side",
                "branch",
                "signal",
                "terms",
                "group",
                "a0",
            )
        },
        entry_day=day,
        entry=px / 100,
        used=amount,
        cost=cost,
        received=0.0,
        peak=cost,
        units=amount / cost,
        recent=[],
        days=0,
        approved_extra=0,
        pieces=exits.pieces(order["terms"]["style"]),
    )


def fill(tick, item, event, buy, terms):
    """申报来自晨核。收盘只能检查是否严格穿价及估值，不能生成新委托。"""
    if not item or not item["approved" if buy else "submit"]:
        why = (
            "缺少有效晨核，核对实际委托"
            if not item
            else ("、".join(item["reasons"]) if buy else item["note"])
        )
        event.update(
            kind="取消" if buy else "延卖", why=why, verify=not item or not buy
        )
        return 0
    check(
        tick is not None
        and item["code"] == event["code"]
        and item["wallet"] == event["wallet"],
        "晨核与证券或侧别不符",
    )
    if not tick["traded"]:
        event.update(kind="未成交" if buy else "延卖", why="停牌", verify=True)
        return 0
    check(
        pf.bounded(tick) and (not buy or not tick["st"]),
        "晨核与收盘状态不符，请核对真实委托",
    )
    bounds = tick["pre_close"], tick["down_limit"], tick["up_limit"]
    limit = (
        pf.limit_price(*bounds, terms["cap_bp"]) if buy else exits.quote(terms, *bounds)
    )
    check(
        (
            item["reference_fen"],
            item["floor_fen"],
            item["ceiling_fen"],
            item["limit_fen"],
        )
        == (*bounds, limit),
        "晨核和日线价格边界不一致",
    )
    op = tick["open"]
    event.update(
        limit=limit / 100,
        opening=op / 100,
        high=tick["high"] / 100,
        low=tick["low"] / 100,
    )
    extreme = tick["low"] if buy else tick["high"]
    crossed = (
        extreme < limit
        if buy
        else extreme > limit and (op > tick["down_limit"] or not tick["st"])
    )
    if not crossed:
        contact = extreme == limit
        event.update(
            kind=("仅触价" if contact else "未成交") if buy else "延卖",
            why="仅触价，未计成交" if contact else "未严格穿价或不可卖",
            verify=contact or not buy,
        )
        return 0
    direct = tick["auction"]
    improved = op < limit if buy else op > limit
    quote = (
        min(limit, op if direct else tick["high"])
        if buy
        else max(limit, op if direct else tick["low"])
    )
    event.update(
        kind="模型买入" if buy else "模型卖出",
        price=quote / 100,
        auction=direct,
        verify=improved and not direct,
    )
    event["evidence"] = pf.fill_basis(event)
    event["why"] = event["evidence"]
    return quote


def mark(p, tick):
    p["days"] += 1
    p["stale"] = not tick["traded"]
    if tick["traded"]:
        p["latest"] = tick["close"] / 100
        p["mark"] = p["latest"] * tick["factor"]
        p["peak"] = max(p["peak"], p["mark"])
    check(p.get("mark", 0) > 0, "持仓缺少有效盯市值")
    p["recent"] = [*p["recent"], p["mark"]][-4:]
    p["return"] = p["mark"] / p["cost"] - 1


def close_wallet(wallet, pos, day):
    gain = pos["received"] / pos["used"] - 1
    rows = wallet["history"][str(pos["side"])]
    rows.append([day, gain])
    del rows[: -cfg.WINDOW]
    wallet["closed"] += 1
    wallet["won"] += int(gain > cfg.EPS)
    return gain


def settle(last, day, receipt, ticks):
    """receipt 必须已验回读，未确认传 None。新买先扣原侧额度，原卖随后结算。"""
    check(last["date"] < day == last["next_day"], "账户未按下一交易日承接")
    validate_orders(last)
    book = deepcopy(last["account"])
    positions = book["positions"]
    groups = book["open_groups"]
    events = []
    buys = {d["wallet"]: d for d in receipt["decisions"]} if receipt else {}
    sells = {(d["wallet"], d["part"]): d for d in receipt["exits"]} if receipt else {}
    for o in last["orders"]:
        w, code = o["wallet"], o["code"]
        wallet = book["wallets"][w]
        item = buys.get(w)
        tick = ticks.get(code)
        event = dict(
            wallet=w, day=day, signal=o["signal"], code=code, budget=o["budget"]
        )
        events.append(event)
        px = fill(tick, item, event, True, o)
        if not px:
            continue
        p = acquire(o, day, px, tick["factor"], item["limit_fen"])
        wallet["cash"] -= p["used"]
        group = groups.setdefault(p["signal"], dict(code=code, cost=0.0, release=0.0))
        group["cost"] += p["used"]
        event.update(used=p["used"], factor=tick["factor"])
        positions.append(p)
    survivors = []
    for p in sorted(positions, key=lambda x: cfg.SIDES.index(x["wallet"])):
        w, code, sig = p["wallet"], p["code"], p["signal"]
        wallet = book["wallets"][w]
        tick = ticks[code]
        unsold = []
        for x in p["pieces"]:
            if not x["trigger"]:
                unsold.append(x)
                continue
            check(
                p["entry_day"] <= x["trigger"] < x["due"] <= day and p["days"] >= 1,
                "不可当日卖出或提前卖出",
            )
            event = dict(
                wallet=w,
                part=x["part"],
                pct=x["pct"],
                day=day,
                code=code,
                signal=sig,
                entry_day=p["entry_day"],
                due=x["due"],
                trigger=x["trigger"],
                exit_reason=x["reason"],
                waited=x["waited"],
            )
            events.append(event)
            item = sells.get((w, x["part"]))
            if item:
                check(
                    (item["entry_day"], item["pct"], item["trigger"], item["due"])
                    == (p["entry_day"], x["pct"], x["trigger"], x["due"]),
                    "分批卖出时点或比例不一致",
                )
            px = fill(tick, item, event, False, x)
            if not px:
                x["waited"] += 1
                unsold.append(x)
                continue
            proceeds = p["units"] * (x["pct"] * 0.01) * (px * 0.01 * tick["factor"])
            wallet["cash"] += proceeds
            p["received"] += proceeds
            groups[sig]["release"] += proceeds
            event.update(
                release=proceeds,
                factor=tick["factor"],
                reopened=tick["open"] == tick["down_limit"],
            )
        p["pieces"] = unsold
        if unsold:
            mark(p, tick)
            survivors.append(p)
        else:
            events[-1]["closed_return"] = close_wallet(wallet, p, day)
    book["positions"] = survivors
    for sig in list(groups):
        if not any(p["signal"] == sig for p in survivors):
            g = groups.pop(sig)
            book["closed"] += 1
            # 分年统计与总账共用一次浮点比较，避免微小盈亏在两种算法下跨界。
            won = g["release"] > g["cost"] * (1 + cfg.EPS)
            book["won"] += int(won)
            last_sale = next(
                e
                for e in reversed(events)
                if e["signal"] == sig and e["kind"] == "模型卖出"
            )
            last_sale["group_return"] = g["release"] / g["cost"] - 1
            last_sale["group_won"] = won
    cash = sum(a["cash"] for a in book["wallets"].values())
    nav = cash + sum(value(p) for p in survivors)
    peak = max(nav, book["high"])
    dd = 1 - nav / peak
    book.update(
        cash=cash,
        nav=nav,
        high=peak,
        drawdown=dd,
        max_drawdown=max(book["max_drawdown"], dd),
    )
    check(
        same(
            cash,
            last["account"]["cash"]
            + sum(e.get("release", 0) - e.get("used", 0) for e in events),
        ),
        "现金与成交金额不符",
    )
    validate(book, day)
    return book, events


def decide_exits(book, day, next_day, regime, signal):
    for p in book["positions"]:
        exits.evaluate(p, day, next_day, regime, bool(signal))
    validate(book, day)
