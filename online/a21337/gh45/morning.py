"""盘前只核风险、停牌和正式价格边界。两侧同股只查询一次，申报逐侧、逐份保留。"""

from __future__ import annotations

import json

import pandas as pd

from config import a21337_gh45 as cfg
from .. import portfolio as pf, preopen, provider as src, risk
from ..archive import hash_record
from ..provider import check
from . import account, exits


def capture(pro, cal, last, cache):
    day = cal["day"]
    codes = sorted({o["code"] for o in last["orders"]})
    symbols = set(codes) | {p["code"] for p in last["account"]["positions"]}
    check(len(codes) <= 1, "同晚只允许一个首名")
    st = (
        preopen.refreshed(pro, day, "stock_st", "ts_code,trade_date") if codes else None
    )
    limits = preopen.refreshed(
        pro, day, "stk_limit", "ts_code,trade_date,pre_close,up_limit,down_limit"
    )
    halt = src.one_day(pro, day, "suspend_d", optional=True)

    def keep(frame):
        return json.loads(
            frame[frame.index.isin(symbols)]
            .rename_axis("ts_code")
            .reset_index()
            .to_json(orient="records", force_ascii=False)
        )

    source = dict(
        day=day,
        previous=last["date"],
        previous_sha256=last["sha256"],
        limits=keep(limits),
        halt=keep(halt),
        price_count=len(limits),
    )
    if codes:
        master = src.master(pro, day)
        feed = risk.load_risk(pro, cal, "morning", cache, codes)
        source.update(master=keep(master), st=keep(st), st_count=len(st), feed=feed)
    return source


def exit_order(p, x, day, limits, halt):
    code = p["code"]
    check(
        p["entry_day"] <= x["trigger"] < x["due"] <= day
        and ((x["waited"] == 0) == (day == x["due"])),
        "T+1 或待卖时钟异常",
    )
    item = dict(
        wallet=p["wallet"],
        part=x["part"],
        code=code,
        name=p["name"],
        entry_day=p["entry_day"],
        pct=x["pct"],
        remaining_pct=x["pct"] / sum(y["pct"] for y in p["pieces"]) * 100,
        reason=x["reason"],
        trigger=x["trigger"],
        due=x["due"],
        waited=x["waited"],
        submit=False,
    )
    if preopen.halted(halt, code):
        item["note"] = "开盘停牌，保留待卖"
    elif code not in limits.index:
        item["note"] = "无官方报价，人工核对"
    else:
        try:
            ref, lo, hi = (
                pf.fen(limits.at[code, k])
                for k in ("pre_close", "down_limit", "up_limit")
            )
            price = exits.quote(x, ref, lo, hi)
            item.update(
                reference_fen=ref,
                floor_fen=lo,
                ceiling_fen=hi,
                limit_fen=price,
                submit=True,
                note="按分侧原份额申报，未成继续待卖",
            )
        except (TypeError, ValueError, OverflowError):
            item["note"] = "边界异常，人工核对原卖单"
    return item


def calculate(day, last, source):
    account.validate_orders(last)
    check(day == last["next_day"] > last["date"], "晨核与原计划日期不匹配")
    result = dict(
        code=last["code"],
        signal_day=last["date"],
        branch=last["branch"],
        account=last["account"],
        has_sell=last["has_sell"],
        has_buy=False,
        approved=False,
        decisions=[],
        exits=[],
    )
    owned = last["account"]["positions"]
    if not last["orders"] and not last["has_sell"]:
        check(source is None, "无委托不应出现晨核行情")
        result["decision"] = "持仓跟踪，无待报单" if owned else "无候选，空仓"
        return result
    check(
        source
        and (source["day"], source["previous"], source["previous_sha256"])
        == (day, last["date"], last["sha256"])
        and 4500 <= source["price_count"] < 5800,
        "晨核源材料错日、错版或缺少报价",
    )

    def frame(field):
        records = source[field]
        data = pd.DataFrame(records).set_index("ts_code") if records else pd.DataFrame()
        check(field == "halt" or data.index.is_unique, "晨核证券重复")
        return data

    limits, halt = frame("limits"), frame("halt")
    sell = [
        exit_order(p, x, day, limits, halt)
        for p in owned
        for x in p["pieces"]
        if x["trigger"]
    ]
    buy = []
    if last["orders"]:
        feed = source["feed"]
        extra = feed.get("issuer", {})
        check(
            0 < source["st_count"] < 900
            and feed["day"] == day == feed["through"]
            and feed["phase"] == "morning"
            and isinstance(feed.get("manual_reviews"), list)
            and extra.get("code") == last["code"]
            and extra.get("day") == day
            and hash_record(risk.merge_issuer(feed, extra)) == hash_record(feed),
            "晨核风险时点或逐股核验异常",
        )
        blocked = risk.screen(feed)["blocked"]
        master, st = frame("master"), frame("st")
        for o in last["orders"]:
            item = preopen.order_check(o, day, master, st, limits, halt, blocked)
            item.update(wallet=o["wallet"], cap_bp=o["cap_bp"], bp=o["bp"])
            buy.append(item)
        result["feed_sha256"] = hash_record(feed)
    approved = sum(x["approved"] for x in buy)
    exits_ok = sum(x["submit"] for x in sell)
    return dict(
        **{
            **result,
            "approved": bool(approved),
            "has_buy": bool(approved),
            "decisions": buy,
            "exits": sell,
        },
        preopen_sha256=hash_record(source),
        decision=f"买入通过 {approved}/{len(buy)} 侧，卖出可报 {exits_ok}/{len(sell)} 份",
    )


def material(cache, day):
    return cache / cfg.VERSION / "morning" / (day + ".json")


def review(pro, cal, last, cache, *, save):
    day = cal["day"]
    check(last["date"] == cal["previous"] < day == last["next_day"], "晨核交易日不连续")
    account.validate_orders(last)
    source = (
        capture(pro, cal, last, cache) if last["orders"] or last["has_sell"] else None
    )
    result = calculate(day, last, source)
    if save and source:
        src.store(material(cache, day), source)
    return result


def verify(cache, last, receipt):
    day = receipt["date"]
    path = material(cache, day)
    source = None
    if last["orders"] or last["has_sell"]:
        check(path.is_file(), "GH45 晨核源材料缺失")
        source = json.loads(path.read_bytes())
    result = calculate(day, last, source)
    check(
        all(
            k in receipt and hash_record(receipt[k]) == hash_record(value)
            for k, value in result.items()
        )
        and all(
            (k in receipt) == (k in result) for k in ("feed_sha256", "preopen_sha256")
        ),
        "晨核与原计划、盘前风险或报价不能互证",
    )
