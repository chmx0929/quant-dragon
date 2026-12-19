"""统一校验选股漏斗。账本、收盘摘要和飞书使用同一次决策的计数与实股名单。"""

from __future__ import annotations

import json
import math
from config import a21337 as cfg
from . import model, sizing
from .provider import check
from .risk import MAIN

LABELS = {
    "base": "基础池",
    "allowed": "风险后",
    "liquid": "基础量价后",
    "group": "同群后",
    "technical": "条件后",
    "market": "市场门后",
    "ranking": "排序层",
    "momentum": "v4新门槛",
    "final": "最终买单",
}


RANK_FIELDS = frozenset(
    {
        "funnel_ranking",
        "funnel_momentum",
        "top_code",
        "top_name",
        "top_score",
        "momentum_pass",
    }
)
STOCK_FIELDS = frozenset({"funnel_last", "funnel_stocks"})


def original_omissions(checksum):
    """只允许两份精确匹配的旧件缺失各自在升级之前尚未入档的字段。"""
    if checksum == cfg.FIRST_RUN_SHA:
        return RANK_FIELDS | STOCK_FIELDS
    if checksum == cfg.FIRST_REGULAR_SHA:
        return RANK_FIELDS
    return frozenset()


def last_nonzero(counts):
    return next((key for key in reversed(LABELS) if counts[key]), None)


def layers(plan):
    """还原九个数值层。17、18 日原件均未过市场门，只有这两份旧档可缺两项新计数。"""
    data = plan["funnel_counts"]
    legacy = bool(original_omissions(plan.get("sha256")))
    combined = {
        **data,
        "ranking": plan.get("funnel_ranking", 0 if legacy else None),
        "momentum": plan.get("funnel_momentum", 0 if legacy else None),
    }
    check(
        set(data) == set(LABELS) - {"ranking", "momentum"}
        and set(combined) == set(LABELS)
        and all(type(v) is int and v >= 0 for v in combined.values()),
        "漏斗层数缺失或计数非法",
    )
    ordered = {k: combined[k] for k in LABELS}
    seq = list(ordered.values())
    check(all(x >= y for x, y in zip(seq, seq[1:])), "漏斗存在股票数逆增")
    return ordered


def validate(plan):
    """独立于展示，校验分支、市场门、首名、动量、最终订单及最后非零层之间的关系。"""
    omitted = original_omissions(plan.get("sha256"))
    required = (RANK_FIELDS | STOCK_FIELDS) - omitted
    if "history" in plan or plan.get("rule") == cfg.RULE_PROFILE:
        required |= {"first_ma5"}
    check(required <= plan.keys(), "缺少排序、动量或漏斗股票字段")
    counts = layers(plan)
    leg, gate = model.branch(plan["market"])
    check(
        plan["side"] == leg.buy
        and plan["branch"] == leg.name
        and plan["market_gate"] is gate
        and counts["market"] == (counts["technical"] if gate else 0)
        and counts["ranking"] == int(counts["market"] > 0)
        and counts["final"] == len(plan["orders"]) == int(plan["has_buy"]),
        "分支、市场门、排序层或最终订单与漏斗不一致",
    )
    ranked = counts["ranking"] == 1
    tested = ranked and leg == cfg.LEADER and "history" in plan
    ma5 = plan.get("first_ma5")
    passed = sizing.momentum_pass(leg.buy, ma5) if tested else None
    check(
        plan.get("momentum_pass") is passed
        and counts["momentum"] == int(ranked and passed is not False),
        "首名动量与漏斗不一致",
    )
    top, name, score = plan.get("top_code"), plan.get("top_name"), plan.get("top_score")
    if ranked:
        check(
            isinstance(top, str)
            and MAIN.fullmatch(top)
            and isinstance(name, str)
            and name.strip()
            and type(score) in (float, int)
            and math.isfinite(score),
            "排序首名或得分缺失",
        )
    elif not omitted:
        legacy_replay = plan.get("kind") == plan.get("mode") == "replay" and plan.get(
            "source_sha256"
        ) in (cfg.FIRST_RUN_SHA, cfg.FIRST_REGULAR_SHA)
        check(
            top == name == "" and score is None and (ma5 is None or legacy_replay),
            "未产生排序候选却记录了首名或动量",
        )
    if plan["has_buy"]:
        order = plan["orders"][0]
        check(
            plan["code"] == order["code"] == top
            and plan["name"] == order["name"] == name
            and plan["rank_score"] == score,
            "最终买单与排序首名不一致",
        )
    else:
        check(
            not plan["code"] and not plan["name"] and plan.get("rank_score") is None,
            "未放行时不得保留拟买证券或得分",
        )
    if plan.get("sha256") != cfg.FIRST_RUN_SHA:
        validate_stocks(
            counts, plan.get("funnel_last"), plan.get("funnel_stocks"), top, name
        )
    return counts


def validate_stocks(counts, last, stocks, top, name):
    check(
        last == last_nonzero(counts)
        and isinstance(stocks, list)
        and len(stocks) == (counts[last] if last else 0),
        "漏斗末层或股票数不符",
    )
    codes = []
    for item in stocks:
        check(isinstance(item, str), "漏斗股票格式错误")
        code, _, symbol = item.partition(" ")
        check(MAIN.fullmatch(code) and symbol.strip(), "漏斗股票缺少主板代码或简称")
        codes.append(code)
    check(codes == sorted(set(codes)), "漏斗股票顺序不符或重复")
    if counts["ranking"]:
        check(stocks == [f"{top} {name}"], "末层股票与排序首名不符")


def first_run_stocks(cache):
    """首跑旁证在名单入档前生成。固定原文摘要，回放还须和原始日线重算的名单一致。"""
    from .archive import hash_record

    path = cache / "snapshot" / cfg.FIRST_RUN / "funnel_v4.json"
    check(path.is_file(), "缺少首跑漏斗股票旁证")
    data = json.loads(path.read_bytes())
    check(
        hash_record(data) == cfg.FIRST_RUN_FUNNEL_SHA
        and data["plan"] == f"plan_{cfg.FIRST_RUN}_v4",
        "首跑漏斗股票旁证与原件不符",
    )
    return data["last"], data["stocks"]
