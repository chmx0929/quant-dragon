"""v4 分支预算。只从上一篇正式账本和本日已核销的模型卖出事件向前推进。"""

from __future__ import annotations

import math
from config import a21337 as cfg
from . import portfolio as pf
from .provider import check, date


def empty():
    return {str(side): [] for side in cfg.BRANCHES}


def validate(history, day, account):
    """不允许缺历史时恢复满额。给定同一条档案链，减仓时点必须可重现。"""
    check(
        isinstance(history, dict) and history.keys() == empty().keys(),
        "分支平仓记录缺失",
    )
    seen = set()
    saturated = False
    for rows in history.values():
        check(isinstance(rows, list) and len(rows) <= cfg.WINDOW, "平仓窗口长度错误")
        saturated |= len(rows) == cfg.WINDOW
        # 2026-12-17 盘后首跑可在 18 日结算首笔卖出；此后 v4 的已平仓样本从首跑日开始。
        prior = cfg.FIRST_RUN
        for row in rows:
            check(isinstance(row, list) and len(row) == 2, "平仓样本字段错误")
            sold, gain = row
            date(sold)
            check(prior < sold <= day and sold not in seen, "平仓日期重复、越界或逆序")
            check(
                type(gain) in (float, int) and math.isfinite(gain) and gain >= -1,
                "个股收益非法",
            )
            prior = sold
            seen.add(sold)
    check(
        len(seen) == account["closed"] or (saturated and len(seen) < account["closed"]),
        "平仓样本数与账本不符",
    )


def advance(last, day, events, book):
    """先结算，再把成功卖出的个股持有期复权收益记入原始买入分支。"""
    check(
        last["date"] < day == last["next_day"] and day >= cfg.FIRST_RUN,
        "调仓日期不连续",
    )
    old = last.get("account")
    if day == cfg.FIRST_RUN:
        check(
            last["date"] == cfg.ORIGIN
            and last.get("sha256") == cfg.ORIGIN_SHA
            and last.get("next_day") == day
            and not last.get("position")
            and not last.get("orders"),
            "v4 首跑只承接 v1 空仓交接",
        )
        old = pf.empty()
        history = empty()
    elif day == cfg.EFFECTIVE:
        if last.get("rule") == cfg.RULE_PROFILE and last.get("date") == cfg.FIRST_RUN:
            check(
                last["next_day"] == day
                and last.get("previous") == cfg.ORIGIN
                and last.get("previous_sha256") == cfg.ORIGIN_SHA
                and last.get("history") == empty()
                and last.get("account") == pf.empty()
                and not last.get("orders")
                and not last.get("has_buy")
                and not last.get("has_sell"),
                "v4 首次运行交接不是空仓",
            )
            old = last["account"]
            history = empty()
        else:
            check(
                last["date"] == cfg.PREVIOUS_DAY
                and last["sha256"] == cfg.HANDOFF_SHA
                and last.get("input_sha256") == cfg.HANDOFF_INPUT_SHA
                and old == pf.empty()
                and not last["orders"],
                "v4 只接受指定的 v3 空仓交接",
            )
            history = empty()
    else:
        check(last["date"] >= cfg.EFFECTIVE, "缺少上一交易日的分支历史")
        validate(last.get("history"), last["date"], old)
        history = {k: list(v) for k, v in last["history"].items()}
    sales = [e for e in events if e["kind"] == "模型卖出"]
    check(
        len(sales) <= 1 and book["closed"] == old["closed"] + len(sales),
        "平仓事件数量不符",
    )
    if sales:
        check(
            len(old["positions"]) == 1 and not book["positions"], "模型卖出未对应原持仓"
        )
        pos = old["positions"][0]
        event = sales[0]
        check(
            event["day"] == day
            and event["code"] == pos["code"]
            and event["entry_day"] == pos["entry_day"] < day
            and pos["exit_reason"]
            and pos["trigger"] < day,
            "平仓事件与原始证券或 T+1 不符",
        )
        leg = next((x for x in cfg.BRANCHES.values() if x.name == pos["branch"]), None)
        check(leg is not None, "平仓分支不明")
        key = str(leg.buy)
        history[key] = (history[key] + [[day, event["gain"]]])[-cfg.WINDOW :]
        check(
            math.isclose(
                old["cash"] + pos["units"] * pos["cost"] * (1 + event["gain"]),
                book["cash"],
                rel_tol=1e-11,
                abs_tol=1e-12,
            ),
            "平仓收益与回款不符",
        )
    validate(history, day, book)
    return history


def budget(history, side):
    rows = history[str(side)]
    cumulative = None
    if len(rows) == cfg.WINDOW:
        cumulative = math.prod(1 + gain for _, gain in rows) - 1
        check(math.isfinite(cumulative), "滚动收益非有限数")
    weak = cumulative is not None and cumulative < -cfg.ROLLING_EPS
    return (cfg.REDUCED_BP if weak else cfg.BUDGET_BP), cumulative


def momentum_pass(side, value):
    """只有领涨分支的原始首名受限，缺数或不达标均跳过，绝不重排。"""
    return side != cfg.LEADER.buy or (
        type(value) in (float, int)
        and math.isfinite(value)
        and value >= cfg.MOMENTUM_MIN
    )
