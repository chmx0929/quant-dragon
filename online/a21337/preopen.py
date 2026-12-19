"""盘前只执行风险拦截和限价换算。此处不允许读取当日的实际开盘价、竞价结果或日行情。"""

from __future__ import annotations

from datetime import datetime
import json
from time import sleep

import pandas as pd

from config import a21337 as cfg
from .provider import halted_at
from . import archive, checks, portfolio as pf, provider as src, risk


class AwaitingMarketData(src.InputError):
    """已到晨核时段，但当日公开清单尚未就绪，允许在截止前重新读取。"""


def refreshed(pro, day, endpoint, fields):
    q = src.query(pro, endpoint, fields, trade_date=day, optional=True)
    if q.empty:
        raise AwaitingMarketData(f"{day} {endpoint} 尚未发布，禁止按空名单放行")
    src.check(
        q.trade_date.eq(day).all() and q.ts_code.is_unique, f"{endpoint} 日期或代码异常"
    )
    if endpoint == "stock_st":
        src.check(0 < len(q) < 900, "ST 清单可能被截断")
    else:
        src.check(4500 <= len(q) < 5800, "当日涨跌停表缺失或截断")
    return q.set_index("ts_code")


def halted(frame, code):
    return code in frame.index and halted_at(
        frame.loc[[code], "suspend_timing"].fillna("").astype(str).tolist(), "09:30"
    )


def order_check(order, day, master, st, limits, halt, blocked):
    code = order["code"]
    reasons = list(blocked.get(code, ()))
    if code not in master.index or code in st.index:
        reasons.append("不在当日主板范围或已被风险警示")
    else:
        row = master.loc[code]
        if (
            "ST" in row["name"].upper()
            or "退" in row["name"]
            or row["list_date"] > day
            or (row["delist_date"] and row["delist_date"] <= day)
        ):
            reasons.append("证券状态、上市日期或主板资格异常")
    if halted(halt, code):
        reasons.append("开盘停牌")
    quote = {}
    if code in limits.index:
        try:
            row = limits.loc[code]
            ref = pf.fen(row.pre_close, "官方参考价")
            lower = pf.fen(row.down_limit, "跌停价")
            upper = pf.fen(row.up_limit, "涨停价")
            bid = pf.limit_price(ref, lower, upper, order["cap_bp"])
            quote = dict(
                reference_fen=ref, floor_fen=lower, ceiling_fen=upper, limit_fen=bid
            )
        except (TypeError, ValueError, OverflowError):
            reasons.append("无法确认当日参考价、限价或涨跌停边界")
    else:
        reasons.append("当日无报价边界")
    return dict(
        code=code,
        name=order["name"],
        budget=order["budget"],
        approved=not reasons,
        reasons=reasons,
        **quote,
    )


def exit_checks(positions, limits, halt):
    exits = []
    for p in positions:
        if not p["exit_reason"]:
            continue
        code = p["code"]
        row = dict(
            code=code,
            name=p["name"],
            entry_day=p["entry_day"],
            reason=p["exit_reason"],
            submit=False,
        )
        if halted(halt, code):
            row["note"] = "开盘停牌，保留待卖并人工跟踪"
        elif code not in limits.index:
            row["note"] = "无当日报价，人工核对证券状态"
        else:
            try:
                floor = pf.fen(limits.at[code, "down_limit"])
                ceiling = pf.fen(limits.at[code, "up_limit"])
                ref = pf.fen(limits.at[code, "pre_close"])
                ask = pf.offer_price(p, ref, floor, ceiling)
                row.update(
                    floor_fen=floor,
                    ceiling_fen=ceiling,
                    reference_fen=ref,
                    limit_fen=ask,
                    submit=True,
                    note="按卖出限价申报，未成交保留待卖",
                )
            except (TypeError, ValueError, OverflowError):
                row["note"] = "当日边界异常，人工跟踪原卖出计划"
        exits.append(row)
    return exits


def review(pro, cal, last, cache, *, save=False):
    """同一信号下的候选分别核对，不用当日价格或风险结果替换名单。"""
    day = cal["day"]
    src.check(
        last["date"] == cal["previous"] < day == last["next_day"],
        "前计划与晨核日期不连续",
    )
    account = last.get("account")
    if account is None:
        src.check(
            last["date"] == cfg.ORIGIN
            and last.get("sha256") == cfg.ORIGIN_SHA
            and not last.get("position"),
            "非交接日缺少已锁定的前序账户",
        )
        account = pf.empty()
    owned = pf.validate(account)
    orders = last.get("orders", [])
    positions = account["positions"]
    codes = [item["code"] for item in orders]
    src.check(
        len(codes) == len(set(codes)) and not owned.intersection(codes),
        "拟买名单重复或与持仓冲突",
    )
    src.check(
        all(o["budget"] > 0 for o in orders)
        and sum(o["budget"] for o in orders) <= account["cash"] + pf.EPS,
        "拟买额度超过收盘现金",
    )
    src.check(
        all(
            p["entry_day"] <= last["date"]
            and (not p["trigger"] or p["entry_day"] <= p["trigger"] < day)
            for p in positions
        ),
        "待卖时点与 T+1 不符",
    )
    src.check(
        last["has_buy"] == bool(orders)
        and last["has_sell"] == any(p["exit_reason"] for p in positions),
        "收盘计划与持仓标记不一致",
    )
    result = dict(
        code=last["code"],
        account=account,
        has_buy=False,
        has_sell=last["has_sell"],
        signal_day=last["date"],
        branch=last.get("branch", ""),
        approved=False,
        decisions=[],
        exits=[],
    )
    if not orders and not last["has_sell"]:
        result["decision"] = checks.morning_text([], [], positions)
        return result
    st = refreshed(pro, day, "stock_st", "ts_code,trade_date") if orders else None
    limits = refreshed(
        pro, day, "stk_limit", "ts_code,trade_date,pre_close,up_limit,down_limit"
    )
    halt = src.one_day(pro, day, "suspend_d", optional=True)
    exits = exit_checks(positions, limits, halt)
    decisions = []
    symbols = sorted(set(codes) | owned)

    def selected(frame):
        return json.loads(
            frame.loc[frame.index.isin(symbols)]
            .rename_axis("ts_code")
            .reset_index()
            .to_json(orient="records", force_ascii=False)
        )

    source = dict(
        day=day,
        previous=last["date"],
        limits=selected(limits),
        halt=selected(halt),
        price_count=len(limits),
        st_count=len(st) if st is not None else None,
    )
    if orders:
        master = src.master(pro, day)
        feed = risk.load_risk(pro, cal, "morning", cache, codes)
        risks = risk.screen(feed)
        decisions = [
            order_check(order, day, master, st, limits, halt, risks["blocked"])
            for order in orders
        ]
        result["feed_sha256"] = archive.hash_record(feed)
        source.update(master=selected(master), st=selected(st), feed=feed, risks=risks)
    source.update(decisions=decisions, exits=exits)
    result["preopen_sha256"] = archive.hash_record(source)
    if save:
        src.store(cache / "morning" / (day + ".json"), source)
    allowed = sum(d["approved"] for d in decisions)
    message = checks.morning_text(decisions, exits, positions)
    return {
        **result,
        "decisions": decisions,
        "exits": exits,
        "approved": bool(allowed),
        "has_buy": bool(allowed),
        "decision": message,
    }


def wait_for_publication(invoke, *, clock=None, pause=sleep):
    """外部 09:00 进程在前台等候当天清单。只重试明确未发布的数据，不后台补跑。"""
    now = clock or (lambda: datetime.now(src.SH))
    # 调用方每次重试都重新校验日历、时段、文件锁和已封存凭据。
    while True:
        try:
            return invoke()
        except AwaitingMarketData as err:
            stamp = now()
            src.check(
                stamp.tzinfo is not None
                and stamp.utcoffset() == src.SH.utcoffset(stamp),
                "缺少上海时区",
            )
            deadline = stamp.replace(hour=9, minute=21, second=45, microsecond=0)
            if stamp >= deadline or stamp.hour != 9:
                raise src.InputError(
                    "晨核数据截至 09:21:45 仍不齐，取消新买，原待卖需人工核实"
                ) from err
            next_check = stamp.replace(hour=9, minute=19, second=50, microsecond=0)
            delay = max(10.0, (next_check - stamp).total_seconds())
            pause(min(delay, (deadline - stamp).total_seconds()))


def verify(cache, receipt):
    """晨间源材料与正式凭据必须同时对应同一张计划。未发出委托时不要求市场数据。"""
    if not receipt["decisions"] and not receipt["exits"]:
        return
    path = cache / "morning" / (receipt["date"] + ".json")
    src.check(path.is_file(), "晨核源数据缺失，先核对原始订单")
    source = json.loads(path.read_bytes())
    src.check(
        archive.hash_record(source) == receipt.get("preopen_sha256")
        and source["day"] == receipt["date"]
        and source["previous"] == receipt["signal_day"]
        and source["decisions"] == receipt["decisions"]
        and source["exits"] == receipt["exits"],
        "晨间快照与封存委托不一致",
    )

    def frame(key):
        values = source[key]
        table = pd.DataFrame(values).set_index("ts_code") if values else pd.DataFrame()
        src.check(key == "halt" or table.index.is_unique, "晨核源数据有重复证券")
        return table

    # 从原时点快照重算。风险复核意见随快照封存，后来的解除决定不能修改历史。
    limits = frame("limits")
    halt = frame("halt")
    if receipt["decisions"]:
        feed = source["feed"]
        src.check(
            archive.hash_record(feed) == receipt.get("feed_sha256")
            and feed["day"] == receipt["date"] == feed["through"]
            and feed["phase"] == "morning"
            and isinstance(feed["manual_reviews"], list),
            "盘前风险凭据日期、时点或内容异常",
        )
        extra = feed.get("issuer", {})
        src.check(
            extra.get("code") == receipt["code"]
            and extra.get("day") == receipt["date"]
            and archive.hash_record(risk.merge_issuer(feed, extra))
            == archive.hash_record(feed),
            "盘前逐股复核与候选或风险并集不一致",
        )
        verified = risk.screen(feed)
        src.check(
            archive.hash_record(verified) == archive.hash_record(source["risks"]),
            "盘前风险复核不能重现",
        )
        legs = [leg for leg in cfg.BRANCHES.values() if leg.name == receipt["branch"]]
        src.check(len(legs) == 1, "晨核分支不存在")
        master, st = frame("master"), frame("st")
        cap_bp = legs[0].cap if receipt.get("rule") == cfg.RULE_PROFILE else 0
        for item in receipt["decisions"]:
            order = dict(
                code=item["code"],
                name=item["name"],
                budget=item["budget"],
                cap_bp=cap_bp,
            )
            expected = order_check(
                order, source["day"], master, st, limits, halt, verified["blocked"]
            )
            src.check(item == expected, "原始价格、证券状态和风险不能重现晨核买单")
    expected = exit_checks(receipt["account"]["positions"], limits, halt)
    src.check(expected == receipt["exits"], "原始价格或停牌记录不能重现晨核卖单")
