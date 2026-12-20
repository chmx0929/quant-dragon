"""从收盘截面生成 GH45 计划。首跑保留 v4 当日日结，账户只初始化一次。"""

from __future__ import annotations

import json

from config import a21337_gh45 as cfg
from .. import labels, model, portfolio as pf, provider as src, risk
from ..archive import hash_record
from ..provider import check
from . import account, eligibility, market, strategy


def ticks(last, quotes, matched, receipt):
    """仅取需要估值或成交的股票。没有盘前授权的买单不使用当日日线判断。"""
    selected = {p["code"] for p in last["account"]["positions"]}
    if receipt:
        selected.update(d["code"] for d in receipt["decisions"] if d["approved"])
    seen = set(matched)
    out = {}
    for code in sorted(selected):
        check(code in quotes.index, "委托或持仓缺少当日报价 " + code)
        item = pf.quote(quotes.loc[code])
        item["auction"] = code in seen
        out[code] = item
    return out


def material(cache, day):
    return cache / cfg.VERSION / "evidence" / day


def evidence(cache, day, groups, screen, index, *, save):
    folder = material(cache, day)
    for name, payload in (("groups", groups), ("screen", screen), ("index", index)):
        path = folder / (name + ".json")
        if save:
            src.store(path, payload)
        check(
            path.is_file()
            and hash_record(json.loads(path.read_bytes())) == hash_record(payload),
            "GH45 收盘证据与原行情复算不符 " + name,
        )


def quote_index(cache, day):
    path = material(cache, day) / "index.json"
    check(path.is_file(), "缺少 GH45 指数原件 " + day)
    return json.loads(path.read_bytes())


def authorize(last, receipt, dispatch):
    from ..archive import executable

    if dispatch is not None:
        check(executable(receipt), "无可申报晨核却存在确认凭证")
        return receipt, ""
    if executable(receipt):
        return None, "晨核缺少 09:23 前确认，取消新增、保留原待卖，人工核对真实委托"
    if not receipt and (last["has_buy"] or last["has_sell"]):
        return None, "缺少本日晨核，取消新增、保留原待卖，人工核对持仓"
    return receipt, ""


def reconcile(last, day, next_day, receipt, dispatch, prices, regime, signal):
    if day == cfg.FIRST_RUN:
        check(
            last["sha256"] == cfg.HANDOFF_SHA
            and receipt
            and receipt["sha256"] == cfg.HANDOFF_MORNING_SHA
            and dispatch is None
            and not prices,
            "GH45 首跑不允许重结旧账",
        )
        return account.empty(), []
    effective, _ = authorize(last, receipt, dispatch)
    book, events = account.settle(last, day, effective, prices)
    account.decide_exits(book, day, next_day, regime, signal)
    return book, events


def calculate(cal, inputs, last, receipt, dispatch, context, index):
    day = cal["day"]
    first = day == cfg.FIRST_RUN
    check(
        (first and day == last["date"] and cal["next"] == cfg.EFFECTIVE)
        or (not first and cal["previous"] == last["date"] < day == last["next_day"]),
        "前序日切日期不一致",
    )
    check(
        inputs.feed["day"] == day
        and inputs.feed["phase"] == "close"
        and inputs.feed["through"] == cal["next"],
        "风险数据日期或阶段错误",
    )
    # 18 日按原始快照原样回放。常规任务同时继承各历史交易日已知的整理期等状态。
    view = (
        inputs.prices
        if first
        else eligibility.apply(inputs.prices, context["restricted"])
    )
    panel = model.build(cal, view, inputs.master, inputs.limits, anchors=inputs.earlier)
    quotes = inputs.prices[day].reindex(panel.codes)
    quote_fields = ("pre_close", "low", "high", "down_limit", "up_limit")
    conflicts = model.price_conflicts(
        panel, *(quotes[name].to_numpy(float) for name in quote_fields)
    )
    screen = risk.screen(inputs.feed)
    groups = labels.describe(panel)
    flow, runs = market.daily(
        day, quotes, panel.valid, panel.market, index, context["runs"]
    )
    check(
        context["rows"][-1]["day"] == cal["previous"]
        and [v[0] for v in context["memory"]["recent"]]
        == cal["sessions"][-cfg.ACTIVITY - 1 : -1],
        "市场统计或机会日历与交易日错位",
    )
    if first:
        check(
            hash_record(flow) == hash_record(context["first_row"])
            and hash_record(index) == hash_record(context["index"])
            and inputs.checksum == cfg.HANDOFF_INPUT_SHA
            and hash_record(groups) == last["groups_sha256"]
            and hash_record(screen) == last["screen_sha256"],
            "GH45 与 18 日原件、独立预热截面不一致",
        )
    regime = market.factors([*context["rows"], flow], panel.market)
    decision = strategy.select(
        panel, regime, screen["blocked"], conflicts, inputs.prices, groups
    )
    effective, message = authorize(last, receipt, dispatch)
    prices = (
        {}
        if first
        else ticks(last, inputs.prices[day], inputs.execution["matched"], effective)
    )
    book, events = reconcile(
        last, day, cal["next"], receipt, dispatch, prices, regime, decision["signal"]
    )
    strategy.finish(decision, book, context["memory"], day)
    account.validate_orders(dict(date=day, account=book, **decision))
    messages = [message, inputs.execution["warning"]]
    if conflicts:
        messages.append("价格范围冲突，暂停新买 " + " ".join(conflicts[:6]))
    if any(e.get("verify") for e in events):
        messages.append("含未确认、触价、估价或延卖事件，请核对实际委托和剩余份额")
    record = dict(
        **decision,
        signal_day=day,
        next_day=cal["next"],
        account=book,
        events=events,
        morning_sha256=receipt["sha256"] if receipt else None,
        dispatch_sha256=dispatch,
        input_sha256=inputs.checksum,
        groups_sha256=hash_record(groups),
        screen_sha256=hash_record(screen),
        index_sha256=hash_record(index),
        observation=flow,
        runs=runs,
        settlement_ticks=prices,
        risk_count=len(screen["blocked"]),
        pending_count=len(screen["pending"]),
        auction_source=inputs.execution["source"],
        warning="。".join(v for v in messages if v),
    )
    if first:
        record.update(
            bootstrap_sha256=hash_record(context),
            handoff_rule=last["rule"],
            initialization="v4 空仓交接，两侧本金各半，四组已平仓和首名成交额历史均从空开始",
        )
    else:
        record.update(
            eligibility_sha256=cfg.ELIGIBILITY_SHA,
            history_restrictions_sha256=hash_record(context["restricted"]),
            name_restrictions=eligibility.additions(
                inputs.master, day, inputs.prices[day]
            ),
        )
    return record, groups, screen


def advance(context, current):
    updated = dict(
        rows=[*context["rows"], current["observation"]][1:],
        runs=current["runs"],
        memory=current["memory"],
    )
    if current["date"] != cfg.FIRST_RUN:
        updated["restricted"] = eligibility.roll(
            context["restricted"],
            updated["rows"],
            current["date"],
            current["name_restrictions"],
        )
    return updated
