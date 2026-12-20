"""GH45 模型计划、分侧持仓和晨核。沿用专簿年度表头与回读约束。"""

from __future__ import annotations

from config import a21337_gh45 as cfg
from .. import archive as old, provider as src, report as sheets
from ..archive import executable, hash_record
from ..provider import check
from . import account, eligibility, journal, strategy

WORKBOOK = sheets.WORKBOOK
STATUS = ["策略", "参数指纹", "档案校验"]
MORNING = [
    "档案",
    "来源计划",
    "原候选",
    "放行情况",
    "限价与核对动作",
    "开盘前持仓",
    "模型账户",
    *STATUS,
]
PLAN = [
    "档案",
    "下一交易日",
    "分支",
    "市场门",
    "情绪分",
    "涨停家数",
    "上涨占比",
    "站上前20日均线",
    "成交额比",
    "候选",
    "简称",
    "同群概念",
    "同群ETF",
    "同群期货",
    "下一交易日动作",
    "规则说明",
    "待核风险数",
    *STATUS,
]
HOLD = [
    "档案",
    "日终核对",
    "收盘持仓",
    "次日动作",
    "净值",
    "可用现金占比",
    "已平仓",
    "盈利笔数",
    "胜率",
    "累计收益",
    "当前回撤",
    "最大回撤",
    "开盘证据",
    "记录类型",
    *STATUS,
]


def key(d):
    return f"{d['kind']}_{d['date']}_gh45"


def text(items):
    return "。".join(x for x in items if x)


def side(w):
    return cfg.TITLES[w]


def source_plan(d):
    """同日可能有两个版本，晨核同时注明 GH45 行键和所绑定的原件摘要。"""
    return f"plan_{d['signal_day']}_gh45 · {d['previous_sha256'][:16]}"


def review(p):
    if all(x["trigger"] for x in p["pieces"]):
        return "余量已全部转待卖"
    t = p["terms"]
    label = f"基准第{t['span']}日"
    info = p.get("review")
    if not info or not t["extra"]:
        return label
    score = "h2" if t["style"] == "G" else "h12"
    detail = f"{score.upper()} {info[score]:+.2f}，M7 {info['m7']:+.2f}"
    if info["renew"]:
        detail += "，本晚通过续持"
    return label + "，" + detail


def state(book):
    out = []
    for p in book["positions"]:
        pending = []
        for x in p["pieces"]:
            if x["trigger"]:
                price = (
                    f"前两应卖日上浮{x['lift_bp']}基点"
                    if x["lift_bp"] and x["waited"] < cfg.LIFT_DAYS
                    else "当日跌停价"
                )
                pending.append(
                    f"原仓{x['pct']}% {x['reason']}，{x['trigger']}触发，首次应卖{x['due']}，已延{x['waited']}日，{price}"
                )
            else:
                pending.append(f"原仓{x['pct']}%未触发")
        out.append(
            f"{side(p['wallet'])} {p['code']} {p['name']} {p['branch']}，{p['entry_day']}买入"
            f" ¥{p['entry']:.2f}，第{p['days']}日，余原仓{account.remaining(p):.0%}，"
            f"市值占净值{account.value(p) / book['nav']:.2%}，余仓复权浮动{p['return']:+.2%}"
            + ("，停牌沿用估值" if p["stale"] else "")
            + "，"
            + review(p)
            + (f"，首次批准{p['approved_extra']}晚" if p["approved_extra"] else "")
            + "，"
            + "，".join(pending)
        )
    return text(out) or "双侧空仓"


def capital(book):
    ratios = "，".join(
        f"{side(w)}现金占{a['cash'] / book['nav']:.2%}"
        for w, a in book["wallets"].items()
    )
    return f"模型净值{book['nav']:.7f}，{ratios}"


def instruction(d):
    parts = []
    if executable(d):
        parts.append("须在09:23前完成飞书回读与本地确认才有效，补表不授权")
    for x in d["decisions"]:
        name = f"{side(x['wallet'])} {x['code']} {x['name']}"
        if x["approved"]:
            parts.append(
                f"{name} 买限¥{x['limit_fen'] / 100:.2f}，占本侧{x['bp'] / 100:.2f}%，"
                f"占总净值{x['budget'] / d['account']['nav']:.3%}，按限价定量，未成不追"
            )
        else:
            parts.append(f"{name} 取消买入，" + "、".join(x["reasons"]))
    for x in d["exits"]:
        name = f"{side(x['wallet'])} {x['code']} {x['name']} {x['entry_day']}原仓{x['pct']}%（本侧现余的{x['remaining_pct']:.0f}%）"
        parts.append(
            name
            + (
                f" 卖限¥{x['limit_fen'] / 100:.2f}，{x['reason']}，未成保留"
                if x["submit"]
                else " 暂不报，" + x["note"]
            )
        )
    return text(parts) or "无委托，仅核对持仓"


def amounts(d):
    parts = []
    for w in cfg.SIDES:
        a = d["allocation"]["sides"][w]
        order = next((o for o in d["orders"] if o["wallet"] == w), None)
        msg = f"{side(w)}{a['reason']}"
        if order:
            msg += f"，本侧{order['bp'] / 100:.2f}%，总净值{order['budget'] / d['account']['nav']:.3%}，折让{-order['cap_bp']}基点"
        parts.append(msg)
    return text(parts)


def tomorrow(d):
    parts = []
    if d["has_buy"]:
        parts.append(f"{d['code']} {d['name']}，{amounts(d)}")
    for p in d["account"]["positions"]:
        due = sum(x["pct"] for x in p["pieces"] if x["trigger"])
        msg = f"{side(p['wallet'])} {p['code']} {p['name']}"
        parts.append(
            msg + (f" 待核卖出原仓{due}%，各份分别定价" if due else " 继续跟踪")
        )
    if not d["has_buy"]:
        parts.append(f"无新买，{d['reason']}")
    return text([*parts, d["warning"]])


def adjustment(d):
    """交接原件保持原计算值，补表同时披露独立复核的结果。"""
    if d["date"] != cfg.FIRST_RUN:
        return ""
    audit = eligibility.read(src.CACHE)["adjustment"]
    check(
        (d.get("sha256") or d.get("source_sha256")) == audit["original_plan"]
        and d["funnel_counts"] == audit["funnel_counts"]
        and d["funnel_stocks"] == audit["funnel_stocks"],
        "首跑补充说明与原计划不符",
    )
    promotion = audit["regime"]["weak20"]["promotion"]
    return f"退市整理期复核后晋级弱势分位{promotion:.2%}，{len(audit['changed_groups'])}只同群明细变动，名单、漏斗数量和空仓结论不变"


def rules(d):
    m = d["regime"]
    a = d["allocation"]
    base = f"前20日{'有' if a['prior20'] else '无'}首名，M1 {m['m1']:+.3f}，M7 {m['m7']:+.3f}，近五日最高板合计{m['board5']}，"
    base += (
        f"快慢本金{a['fast_pct']}%/{100 - a['fast_pct']}%"
        if a["reset"]
        else "本日不调拨"
    )
    base += f"，首名成交额历史{a['samples']}/60"
    if a["samples"] < cfg.RANK_MIN:
        base += "，未满20次秩分取零"
    branch = (
        "领涨双侧折让60基点，快侧第4日锁定续期，慢侧80/20分批，第7日触发余量"
        if d["side"] == cfg.LEADER
        else "突破快慢折让40/50基点，快侧第3日起逐晚复核，慢侧第4日到期，两侧回落2%优先"
    )
    return text(
        [
            f"原情绪{d['market']['sentiment']}，成熟情绪{m['mature']}，K风险{'命中' if m['skip'] else '未命中'}",
            base,
            branch,
            adjustment(d),
            "只对可用侧下单，严格低于折后参考价，次晨定价，T+1，未成延卖",
        ]
    )


def settlement(d):
    rows = []
    for e in d["events"]:
        msg = f"{side(e['wallet'])} {e['code']} {e['kind']}"
        if "pct" in e:
            msg += f" 原仓{e['pct']}%"
        if "price" in e:
            msg += f" ¥{e['price']:.2f}，{e['evidence']}"
        else:
            msg += "，" + e["why"]
        if "closed_return" in e:
            msg += f"，本侧已平{e['closed_return']:+.2%}"
        if "group_return" in e:
            msg += f"，同信号合并已平{e['group_return']:+.2%}"
        rows.append(msg)
    return text([d.get("initialization"), *rows, d["warning"]]) or "本日无买卖成交"


def funnel(d):
    counts = d["funnel_counts"]
    check(
        list(counts) == list(strategy.LABELS)
        and counts["final"] == int(bool(d["orders"]))
        and d["signal_day"] == d["date"]
        and d["funnel_last"] == next((k for k in reversed(counts) if counts[k]), None)
        and len(d["funnel_stocks"]) == counts.get(d["funnel_last"], 0),
        "漏斗与实股或买单不符",
    )
    day = d["date"]
    regime = d["regime"]
    m = d["market"]
    rows = [
        [
            day,
            "分支判断",
            sheets._funnel_constraints(d, "branch", counts),
            "—",
            "—",
            "—",
            f"GH45 {d['branch']}",
        ]
    ]
    previous = None
    for k, title in strategy.LABELS.items():
        count = counts[k]
        msg = ""
        if k == "market" and d["side"] == cfg.LEADER:
            rule = f"涨停≥80且原情绪或成熟情绪≥70，实际涨停{m['limit_up']}，原{m['sentiment']}，成熟{regime['mature']}"
        elif k == "mature":
            rule = "领涨开仓另需成熟情绪≥70且涨停≥80，突破沿用原市场门"
            msg = (
                "首名存在用于调拨和慢侧退出，开仓另验资格"
                if counts["momentum"]
                else "无合格首名"
            )
        elif k == "defense":
            rule = "晋级弱势分位≥70%且溢价或高位亏损弱势分位≥70%时不新增"

            def pct(key):
                v = regime["weak20"][key]
                return f"{v:.2%}" if v is not None else "无样本"

            msg = (
                f"晋级{pct('promotion')}，溢价{pct('premium')}，高位亏损{pct('damage')}，"
                + ("触发" if regime["skip"] else "未触发")
            )
            if day == cfg.FIRST_RUN:
                msg = text(["原档" + msg, adjustment(d)])
        elif k == "final":
            rule = "未持该股，价格无冲突，空闲侧按可用预算下单。按股票去重，同股双单只计一只"
            msg = amounts(d)
        else:
            rule = sheets._funnel_constraints(d, k, counts)
        if k == "allowed":
            msg = f"风险名单{d['risk_count']}只，待核{d['pending_count']}项，剔除只计池内证券"
        if k == "market":
            msg = "通过" if d["market_gate"] else "未通过，不排序"
        if k == "ranking":
            msg = (
                f"{d['top_code']} {d['top_name']} 得分{d['top_score']:.6f}"
                if count
                else "无排序候选"
            )
        if k == "momentum":
            msg = (
                "未复核"
                if not counts["ranking"]
                else (
                    "突破不适用"
                    if d["side"] != cfg.LEADER
                    else "通过"
                    if count
                    else "不通过，不递补"
                )
            )
        diff = "—" if previous is None else str(previous - count)
        check(previous is None or previous >= count, "漏斗剔除数为负")
        last = k == d["funnel_last"]
        stocks = "、".join(d["funnel_stocks"]) if last else "—"
        rows.append(
            [
                day,
                title,
                rule,
                str(count),
                diff,
                stocks,
                text(["最后非0层" if last else "", msg]) or "—",
            ]
        )
        previous = count
    return rows


def summary(data):
    if data["kind"] == "closed":
        return f"{data['date']} 休市"
    if data["kind"] == "morning":
        action = text(
            ["来源 " + source_plan(data), data["decision"], instruction(data)]
        )
    else:
        action = text(
            [
                f"{data['branch']}，下个交易日{data['next_day']}",
                tomorrow(data),
                settlement(data),
            ]
        )
    return text(
        [
            data["date"],
            action,
            state(data["account"]),
            capital(data["account"]),
            "仅模型记录，无券商下单",
        ]
    )


def tables(d):
    y = d["date"][:4]
    identifier = key(d)
    status = [d["rule"], d["fingerprint"], d["sha256"][:16]]
    book = d["account"]
    if d["kind"] == "morning":
        return [
            (
                "限价晨核" + y,
                MORNING,
                [
                    identifier,
                    source_plan(d),
                    d["code"],
                    d["decision"],
                    instruction(d),
                    state(book),
                    capital(book),
                    *status,
                ],
            )
        ]
    m = d["market"]
    group = d["orders"][0]["group"] if d["orders"] else None
    names = [
        (group.get(k, {}).get("name") or "未命名") if group is not None else ""
        for k in ("concept", "etf", "commodity")
    ]
    evidence = text(
        [
            f"{side(e['wallet'])} {e['code']} {e['evidence']}"
            for e in d["events"]
            if e.get("evidence")
        ]
    )
    action = tomorrow(d)
    return [
        (
            "限价计划" + y,
            PLAN,
            [
                identifier,
                d["next_day"],
                d["branch"],
                "通过" if d["market_gate"] else "未通过",
                m["sentiment"],
                m["limit_up"],
                f"{m['advance']:.2%}",
                f"{m['above20']:.2%}",
                f"{m['market_vol']:.4f}",
                d["code"],
                d["name"],
                *names,
                action,
                rules(d),
                d["pending_count"],
                *status,
            ],
        ),
        (
            "限价持仓" + y,
            HOLD,
            [
                identifier,
                settlement(d),
                text([state(book), capital(book)]),
                action,
                f"{book['nav']:.7f}",
                f"{book['cash'] / book['nav']:.2%}",
                book["closed"],
                book["won"],
                f"{book['won'] / book['closed']:.2%}"
                if book["closed"]
                else "暂无已平仓",
                f"{book['nav'] - 1:+.2%}",
                f"{book['drawdown']:.2%}",
                f"{book['max_drawdown']:.2%}",
                evidence or "无模型成交",
                "双侧模型，同信号合并，无券商成交",
                *status,
            ],
        ),
        ("限价漏斗" + y, sheets.FUNNEL_COLUMNS, funnel(d)),
    ]


def publish(data):
    """返回经逐行回读确认的档案摘要。漏斗是唯一允许整页换期的页面。"""
    from scripts import feishu_merged as fm
    from scripts.feishu_projects import token

    check(
        data.get("mode") == "model"
        and data.get("rule") == cfg.RULE_PROFILE
        and data.get("fingerprint") == cfg.FINGERPRINT
        and data.get("kind") in ("plan", "morning")
        and data.get("sha256")
        == hash_record({k: v for k, v in data.items() if k != "sha256"}),
        "仅可同步 GH45 正式原档",
    )
    day = data["date"]
    check(data == journal.read(src.LIVE, data["kind"], day), "远端同步与本机封存不符")
    check(token("a21337") == WORKBOOK, "专用工作簿路由错误")
    outgoing = tables(data)
    try:
        tok = fm.tenant_token()
        for table in outgoing:
            if table[1] != sheets.FUNNEL_COLUMNS:
                sheets.append(fm, WORKBOOK, tok, *table)
                continue
            if any(
                d[:4] == day[:4]
                and d > day
                and journal.path(src.LIVE, "plan", d).exists()
                for d in journal.files(src.LIVE)
            ):
                continue
            prior = None
            if day == cfg.FIRST_RUN:
                v4 = old.read(src.LIVE, "plan", day)
                check(v4["sha256"] == cfg.HANDOFF_SHA, "v4 原件不符，拒绝换期")
                prior = sheets.funnel_rows(v4)
            sheets.append_latest(
                fm, WORKBOOK, tok, *table, labels=strategy.LABELS, previous_rows=prior
            )
    except src.InputError:
        raise
    except Exception as exc:
        raise src.InputError(
            f"本地已封存，飞书读取或写入失败 {type(exc).__name__}，请核对后按交接文档恢复"
        ) from None
    return data["sha256"]
