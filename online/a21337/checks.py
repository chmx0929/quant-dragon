"""正式账簿约束。读取和写入时都验证，不能仅信任档案里对自己的描述。"""

from __future__ import annotations

import math

from config import a21337 as cfg
from . import portfolio as pf, sizing, funnel
from .provider import check, date
from .risk import MAIN


def state(plan):
    """除已锁定的空仓交接外，任何计划都必须携带完整账户和固定顺序的买单。"""
    if plan["date"] == cfg.ORIGIN:
        check(
            plan.get("sha256") == cfg.ORIGIN_SHA
            and not plan.get("has_buy")
            and not plan.get("has_sell")
            and not plan.get("position")
            and not plan.get("orders")
            and not plan.get("account")
            and not plan.get("code"),
            "交接起点不符",
        )
        return pf.empty()
    book = plan["account"]
    owned = pf.validate(book)
    orders = plan["orders"]
    codes = [q["code"] for q in orders]
    leg = cfg.BRANCHES.get(plan["side"])
    rule = plan.get("rule")
    v4 = (
        (rule == cfg.RULE_PROFILE)
        if rule is not None
        else (plan["date"] >= cfg.EFFECTIVE)
    )
    cap_bp = leg.cap if v4 and leg is not None else 0
    check(
        leg is not None
        and plan["branch"] == leg.name
        and plan["exit_rule"] == leg.sell
        and plan["hold_days"] == leg.hold
        and plan["entry_cap_bp"] == cap_bp,
        "分支标识和正式规则不匹配",
    )
    check(
        len(owned) <= 1 and (not orders or not owned),
        "单仓账户不能同时持有和预留其他买单",
    )
    check(
        date(plan["date"]) < date(plan["next_day"])
        and plan["date"] == plan["signal_day"],
        "收盘档案日期顺序不符",
    )
    check(
        plan["code"] == ",".join(codes)
        and len(set(codes)) == len(codes) <= 1
        and not owned.intersection(codes)
        and all(MAIN.fullmatch(x) for x in set(codes) | owned),
        "收盘候选顺序、持仓或主板代码异常",
    )
    check(
        plan["has_buy"] == bool(orders)
        and plan["has_sell"] == any(p["exit_reason"] for p in book["positions"]),
        "收盘买卖标记不符",
    )
    check(
        not orders or (plan["market_gate"] and cfg.STATUS == "active"),
        "未放行时不得提交新买",
    )
    bp = cfg.BUDGET_BP
    if v4:
        funnel.validate(plan)
        sizing.validate(plan.get("history"), plan["date"], book)
        bp, rolling = sizing.budget(plan["history"], leg.buy)
        check(
            plan["budget_bp"] == bp and plan["rolling_return"] == rolling,
            "实际预留比例与分支平仓记录不符",
        )
        if orders:
            check(
                plan["first_ma5"] == plan["factors"]["ma5"]
                and sizing.momentum_pass(leg.buy, plan["first_ma5"]),
                "首名动量校验未通过",
            )
    target = pf.budget(book, 1, 0, bp)
    for order in orders:
        check(
            order["exit"] == cfg.exit_terms(leg)
            and order["offer"] == list(cfg.OFFER)
            and order["cap_bp"] == cap_bp
            and order["branch"] == plan["branch"]
            and target > 0
            and math.isclose(order["budget"], target, rel_tol=1.0e-12, abs_tol=1.0e-12),
            "拟买条件、退出条件或预留现金已改变",
        )
    by_name = {v.name: v for v in cfg.BRANCHES.values()}
    for p in book["positions"]:
        original = by_name.get(p["branch"])
        check(
            original is not None
            and p["entry_day"] <= plan["date"]
            and (not p["trigger"] or p["entry_day"] <= p["trigger"] <= plan["date"])
            and p["exit"] == cfg.exit_terms(original)
            and p["offer"] == list(cfg.OFFER)
            and p["signal"] < p["entry_day"]
            and p["days"] >= 1
            and (p["failed_exits"] == 0 or p["exit_reason"]),
            "持有日期或原始退出规则异常",
        )
    return book


def morning_text(decisions, exits, positions):
    if not decisions and not exits:
        return "继续持有" if positions else "无候选，空仓"
    approved = sum(d["approved"] for d in decisions)
    return f"新买放行 {approved}/{len(decisions)}，待卖 {len(exits)}"


def receipt(last, record):
    book = state(last)
    check(
        record["date"] == last["next_day"]
        and record["signal_day"] == record["previous"] == last["date"]
        and record["previous_sha256"] == last["sha256"]
        and record["code"] == last["code"]
        and record["account"] == book
        and record["has_sell"] == last["has_sell"],
        "晨间凭据与前序计划或持仓不符",
    )
    check(last.get("branch", "") == record.get("branch", ""), "晨核分支不符")
    submitted = record["decisions"]
    orders = last.get("orders", [])
    due = [p for p in book["positions"] if p["exit_reason"]]
    check(
        [s["code"] for s in submitted] == [s["code"] for s in orders]
        and record["has_buy"]
        == record["approved"]
        == any(s["approved"] for s in submitted)
        and [s["code"] for s in record["exits"]] == [p["code"] for p in due]
        and record["decision"]
        == morning_text(submitted, record["exits"], book["positions"]),
        "晨核不得改变候选和待卖顺序",
    )
    for item, order in zip(submitted, orders):
        check(
            item["name"] == order["name"]
            and item["budget"] == order["budget"]
            and item["approved"] == (not item["reasons"]),
            "晨核改变预算或放行结果不符",
        )
        if item["approved"]:
            expected = pf.limit_price(
                item["reference_fen"],
                item["floor_fen"],
                item["ceiling_fen"],
                order["cap_bp"],
            )
            check(item["limit_fen"] == expected, "晨核买价不符")
    for item, pos in zip(record["exits"], due):
        check(
            item["name"] == pos["name"]
            and item["entry_day"] == pos["entry_day"] < record["date"]
            and item["reason"] == pos["exit_reason"],
            "待卖日期不符",
        )
        if item["submit"]:
            expected = pf.offer_price(
                pos, item["reference_fen"], item["floor_fen"], item["ceiling_fen"]
            )
            check(item["limit_fen"] == expected, "晨核卖价不符")


def settlement(receipt, events, proof):
    """已执行、仅触价、未成交及带委托价的延卖都必须对应当晨实际放行的那张单。"""
    for event in events:
        kind = event["kind"]
        buy = kind in ("模型买入", "仅触价", "未成交")
        if not buy and not (kind == "模型卖出" or kind == "延卖" and "limit" in event):
            continue
        check(receipt and proof, "日终委托缺晨核或回读凭据")
        items = receipt["decisions" if buy else "exits"]
        check(
            len(items) == 1
            and items[0]["approved" if buy else "submit"]
            and items[0]["code"] == event["code"]
            and items[0]["limit_fen"] == pf.fen(event["limit"]),
            "日终委托与晨核放行、代码或限价不符",
        )
        if kind in ("仅触价", "未成交"):
            low = pf.fen(event["low"])
            limit = items[0]["limit_fen"]
            check(
                low == limit if kind == "仅触价" else low > limit,
                "触价或未成交与最低价不符",
            )
