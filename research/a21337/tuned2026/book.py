"""历史单仓计划簿。成交均为日线核对的模型成交，不接受未来开盘信息参与昨日选股。"""

from __future__ import annotations
import math

from . import spec as cfg
from online.a21337.provider import check


def quote(row):
    """原价用于可成交性判断。复权价只用于持仓、追踪最高值及收益。"""
    op, ref, hi, lo, close, factor = map(
        float,
        (
            row.open,
            row.pre_close,
            row.up_limit,
            row.down_limit,
            row.close,
            row.adj_factor,
        ),
    )
    traded = math.isfinite(op) and op > 0
    marked = math.isfinite(close) and close > 0
    check(
        (not traded and not marked and bool(row.halted))
        or (traded and marked and factor > 0 and math.isfinite(factor)),
        "计划证券缺行情或复权因子",
    )
    bounded = math.isfinite(hi + lo) and hi > lo > 0 and not (hi >= 99999 and lo <= 0.01)
    can = traded and bounded and not row.halted and lo - 1e-8 <= op <= hi + 1e-8
    return dict(
        price=op if traded else None,
        ref=ref if ref > 0 and math.isfinite(ref) else None,
        opening=op * factor if traded else None,
        mark=close * factor if marked else None,
        close=close if marked else None,
        buy=bool(can and not row.st and op < hi - 1e-8 and math.isfinite(ref) and ref > 0),
        sell=bool(can and op > lo + 1e-8),
    )


def reason(position):
    leg = cfg.BRANCHES[position["side"]]
    if position["days"] >= leg.hold:
        return "持有到期"
    if leg.trail and position["mark"] <= position["peak"] * (1 - leg.trail / 100 + 1e-11):
        return "收盘回撤"
    return ""


def settle(day, last, tick, approved):
    """先结算上个交易日生成的计划，再用今日收盘盯市。已有退出信号不可撤销。"""
    check(last["date"] < day == last["next_day"], "不能在非计划日核对开盘")
    pos = last.get("position")
    check(
        not (pos and last["has_buy"]) and bool(last.get("has_sell")) == bool(pos and pos["exit_reason"]),
        "前日计划与单仓持仓冲突",
    )
    event = dict(day=day, kind="空仓", code="")
    if pos:
        pos = pos.copy()
        event.update(code=pos["code"], kind="持有")
        check(
            pos["entry_day"] < day and pos["days"] >= 1 and pos["side"] in cfg.BRANCHES,
            "持有日或原始分支异常",
        )
        if pos["exit_reason"]:
            check(pos["entry_day"] <= pos["trigger"] < day, "退出信号违反 T+1")
            if tick["sell"]:
                event.update(
                    kind="模型卖出",
                    signal=pos["trigger"],
                    entry_day=pos["entry_day"],
                    price=tick["price"],
                    side=pos["side"],
                    why=pos["exit_reason"],
                    gain=tick["opening"] / pos["cost"] - 1,
                    days=pos["days"],
                )
                return None, event
            event.update(kind="延卖", why="停牌、开盘跌停或无可执行报价")
    elif last["has_buy"]:
        leg = cfg.BRANCHES[last["side"]]
        code = last["code"]
        event.update(
            code=code,
            signal=last["date"],
            side=leg.buy,
            price=tick["price"],
            reference=tick["ref"],
        )
        if not approved:
            event.update(kind="取消", why="无有效晨间放行")
        elif not tick["buy"]:
            event.update(kind="取消", why="风险、停牌、开盘涨停或报价无效")
        elif tick["price"] >= tick["ref"] * (1 + leg.cap / 100):
            event.update(kind="取消", why="开盘达到或超过放弃线")
        else:
            check(tick["opening"] > 0 and tick["mark"] > 0, "成交复权价异常")
            event.update(kind="模型买入")
            pos = dict(
                code=code,
                name=last["name"],
                side=leg.buy,
                branch=leg.name,
                entry_day=day,
                signal=last["date"],
                entry=tick["price"],
                cost=tick["opening"],
                peak=tick["opening"],
                days=0,
                exit_reason="",
                trigger="",
            )
    if pos:
        pos["days"] += 1
        if tick["mark"] is not None:
            pos.update(mark=tick["mark"], latest=tick["close"])
            pos["peak"] = max(pos["peak"], pos["mark"])
        pos["stale"] = tick["mark"] is None
        pos["return"] = pos["mark"] / pos["cost"] - 1
        if not pos["exit_reason"]:
            pos["exit_reason"] = reason(pos)
            if pos["exit_reason"]:
                pos["trigger"] = day
    return pos, event


def reconcile(cal, last, morning, raw):
    code = last["code"] if last["has_buy"] else (last.get("position") or {}).get("code")
    if code:
        check(code in raw.index, "持仓或拟买入证券缺行情，先核对证券变更、停牌和退市")
    approved = bool(morning and morning["approved"] and morning["code"] == code)
    return settle(cal["day"], last, quote(raw.loc[code]) if code else None, approved)
