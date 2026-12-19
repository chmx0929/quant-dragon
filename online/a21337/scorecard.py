"""仅汇总生效后已封存并离线复算成功的模型账户。无研究样本或券商回报。"""

from __future__ import annotations

import math
from itertools import groupby

from config import a21337 as cfg
from . import portfolio as pf
from .provider import check


def same(left, right):
    return math.isclose(left, right, abs_tol=pf.EPS, rel_tol=pf.EPS)


def _position_change(previous, current, kind):
    """仅凭相邻已封存账目，核对建仓、原分支、待卖延续和峰值，避免次晨沿用错误持仓。"""
    prior = previous.get("account", pf.empty())
    book = current["account"]
    day = current["date"]
    check(
        same(book["high"], max(prior["high"], book["nav"]))
        and same(book["max_drawdown"], max(prior["max_drawdown"], book["drawdown"])),
        "账户峰值或最大回撤与上一交易日不连续",
    )
    if not book["positions"]:
        if kind == "模型卖出":
            before = prior["positions"][0]
            item = current["events"][0]
            check(
                item["entry_day"] == before["entry_day"]
                and item["signal"] == before["trigger"]
                and item["days"] == before["days"],
                "平仓事件与原始仓位、触发日或持有天数不符",
            )
        return
    pos = book["positions"][0]
    if kind == "模型买入":
        order = previous["orders"][0]
        item = current["events"][0]
        check(
            all(pos[k] == order[k] for k in ("code", "name", "branch", "exit", "offer"))
            and pos["entry_day"] == day
            and pos["signal"] == item["signal"] == previous["date"]
            and pos["days"] == 1
            and pos["failed_exits"] == 0
            and not pos["stale"]
            and same(pos["entry"], item["price"])
            and same(pos["used"], item["used"])
            and same(pos["reserved"], order["budget"])
            and same(item["budget"], order["budget"])
            and same(pos["used"], order["budget"] * item["price"] / item["limit"])
            and same(pos["mark"] / pos["cost"], pos["latest"] / pos["entry"])
            and same(pos["peak"], max(pos["cost"], pos["mark"])),
            "新持仓与原买单、成交价格或预留金额不符",
        )
        old_reason, old_day = "", ""
    else:
        before = prior["positions"][0]
        fixed = (
            "code",
            "name",
            "branch",
            "entry_day",
            "signal",
            "entry",
            "cost",
            "units",
            "reserved",
            "used",
            "exit",
            "offer",
        )
        check(
            all(pos[k] == before[k] for k in fixed)
            and pos["days"] == before["days"] + 1
            and pos["failed_exits"] == before["failed_exits"] + int(kind == "延卖")
            and same(pos["peak"], max(before["peak"], pos["mark"]))
            and (
                not pos["stale"]
                or (pos["mark"] == before["mark"] and pos["latest"] == before["latest"])
            ),
            "持仓成本、分支、盯市或延卖天数不连续",
        )
        old_reason, old_day = before["exit_reason"], before["trigger"]
    expected = old_reason or pf.trigger(pos)
    check(
        pos["exit_reason"] == expected
        and pos["trigger"] == (old_day or (day if expected else "")),
        "退出条件或原待卖触发日被改变",
    )


def movement(previous, current):
    """用上一日的现金和已投入金额复核事件。持仓按复权回报盯市。"""
    prior = previous.get("account", pf.empty())
    book = current["account"]
    day = current["date"]
    check(
        previous["date"] < day == previous["next_day"] and day >= cfg.PREVIOUS_DAY,
        "模型观察期日期不连续",
    )
    held = prior["positions"]
    event = current["events"]
    check(
        len(event) == int(bool(held) or previous["has_buy"]), "持仓与日终事件数量不符"
    )
    expected = set()
    if previous["has_buy"]:
        expected = {"模型买入", "取消", "仅触价", "未成交"}
    elif held:
        expected = {"模型卖出", "延卖"} if previous["has_sell"] else {"持有"}
    kind = event[0]["kind"] if event else ""
    cash = prior["cash"]
    n, w = prior["closed"], prior["won"]
    code = held[0]["code"] if held else ""
    if event:
        item = event[0]
        expected_code = code or previous["code"]
        check(
            item["day"] == day and item["code"] == expected_code and kind in expected,
            "模型事件与原计划、日期或证券不一致",
        )
        if kind in {"模型买入", "模型卖出", "仅触价", "未成交"}:
            check(
                current["morning_sha256"] and current["dispatch_sha256"],
                "模型委托缺晨核或回读凭据",
            )
        if kind in ("模型买入", "模型卖出"):
            pf.fill_basis(item)
        if kind == "模型买入":
            code = expected_code
            cash -= item["used"]
        elif kind == "模型卖出":
            check(held[0]["entry_day"] <= item["signal"] < day, "成交日期违反 T+1")
            cash += held[0]["used"] * (1.0 + item["gain"])
            code = ""
            n += 1
            w += int(item["gain"] > pf.EPS)
    positions = book["positions"]
    check(
        [p["code"] for p in positions] == ([code] if code else []),
        "持仓变动与模型事件不符",
    )
    check(n == book["closed"] and w == book["won"], "模型平仓或盈利笔数不符")
    value = sum(p["used"] * (1.0 + p["return"]) for p in positions)
    check(
        same(cash, book["cash"]) and same(cash + value, book["nav"]),
        "按模型事件复算的资金不符",
    )
    _position_change(previous, current, kind)
    required = previous["has_buy"] or previous["has_sell"]
    return dict(
        date=day,
        before=prior["nav"],
        nav=book["nav"],
        held=bool(positions),
        kind=kind,
        closed=n - prior["closed"],
        won=w - prior["won"],
        missing=required and not current["morning_sha256"],
        review=any(e.get("verify", False) for e in event),
    )


def summarize(rows):
    """跨年浮盈从上年末净值继续。已平仓及盈利笔数归出场日。"""
    initial = high = rows[0]["before"]
    high_at = "initial"
    peak = trough = recovery = None
    worst = 0.0
    for row in rows:
        if row["nav"] > high:
            high, high_at = row["nav"], row["date"]
        current = 1 - row["nav"] / high
        if current > worst:
            worst, peak, trough, recovery = current, high_at, row["date"], None
        elif trough and recovery is None and row["nav"] >= high * (1 - 1.0e-12):
            recovery = row["date"]
    n = sum(r["closed"] for r in rows)
    w = sum(r["won"] for r in rows)
    return dict(
        begin=rows[0]["date"],
        end=rows[-1]["date"],
        trading_days=len(rows),
        initial_nav=initial,
        closing_nav=rows[-1]["nav"],
        closed=n,
        won=w,
        win_rate=w / n if n else None,
        cumulative_return=rows[-1]["nav"] / initial - 1,
        max_drawdown=worst,
        peak=peak,
        trough=trough,
        recovery=recovery,
        holding_days=sum(r["held"] for r in rows),
        model_buys=sum(r["kind"] == "模型买入" for r in rows),
        canceled=sum(r["kind"] == "取消" for r in rows),
        unfilled=sum(r["kind"] in ("未成交", "仅触价") for r in rows),
        deferred_sales=sum(r["kind"] == "延卖" for r in rows),
    )


def current(rows):
    """仅统计 v4 模型日结，含 17 日首次运行。"""
    start = cfg.FIRST_RUN
    active = [r for r in rows if r["date"] >= start]
    return dict(
        profile=cfg.RULE_PROFILE,
        effective=start,
        total=summarize(active) if active else None,
        annual={
            year: summarize(list(group))
            for year, group in groupby(active, key=lambda r: r["date"][:4])
        },
    )


def report(rows, book):
    total = summarize(rows) if rows else None
    if total:
        check(
            total["closed"] == book["closed"]
            and total["won"] == book["won"]
            and same(total["max_drawdown"], book["max_drawdown"])
            and same(total["closing_nav"], book["nav"]),
            "模型全期记录与最新账户不符",
        )
    return dict(
        scope="sealed_model_only",
        effective=cfg.PREVIOUS_DAY,
        total=total,
        annual={
            year: summarize(list(years))
            for year, years in groupby(rows, key=lambda r: r["date"][:4])
        },
        missing_required_mornings=[r["date"] for r in rows if r["missing"]],
        unfilled_dates=[r["date"] for r in rows if r["kind"] in ("仅触价", "未成交")],
        deferred_sale_dates=[r["date"] for r in rows if r["kind"] == "延卖"],
        manual_check_dates=[r["date"] for r in rows if r["review"]],
    )
