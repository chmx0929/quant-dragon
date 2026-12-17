"""限价计划、晨核和持仓报告。只向 A21337 专属工作簿追加，同日复跑必须是原记录。"""

from __future__ import annotations

from config import a21337 as cfg
from . import archive
from .provider import check, InputError

WORKBOOK = "EnCLsqYW9hzwGjtXLzAc2Hfjn5e"


def state(data):
    book = data["account"]
    rows = []
    for p in book["positions"]:
        stage = "待卖" if p["exit_reason"] else "持有"
        rows.append(
            f"{stage} {p['code']} {p['name']}，原分支 {p['branch']}，买于 {p['entry_day']} {p['entry']:.2f} 元，"
            f"第 {p['days']} 日，最近 {p['latest']:.2f} 元，浮动 {p['return']:+.2%}"
            + ("，停牌沿用估值" if p["stale"] else "")
            + (
                f"，{p['trigger']} {p['exit_reason']}，已延 {p['failed_exits']} 日"
                if p["exit_reason"]
                else ""
            )
        )
    return "。".join(rows) if rows else "空仓"


def money(book):
    n = book["closed"]
    rate = f"{book['won'] / n:.2%}" if n else "暂无已平仓"
    return f"模型净值 {book['nav']:.5f}，累计收益 {book['nav'] - 1:+.2%}，现金占比 {book['cash'] / book['nav']:.2%}，已平 {n} 笔，胜率 {rate}，最大回撤 {book['max_drawdown']:.2%}"


def events(data):
    notes = []
    for e in data.get("events", []):
        text = f"{e['kind']} {e['code']}"
        if "price" in e:
            text += f" {e['price']:.2f} 元"
        if "gain" in e:
            text += f"，单笔 {e['gain']:+.2%}"
        if e.get("why"):
            text += "，" + e["why"]
        if e.get("verify"):
            text += "，需人工核对"
        notes.append(text)
    return "。".join(notes) if notes else "今日无委托或持仓变动"


def instructions(d):
    """不显示当日实际开盘价格，不建议追价、加仓或递补。"""
    lines = []
    total = d["account"]["nav"]
    for item in d["exits"]:
        text = f"{item['code']} {item['name']}"
        if item["submit"]:
            text += f" 原持仓按 {item['limit_fen'] / 100:.2f} 元限价卖出，成交价以实际回报为准"
        else:
            text += " 待卖未放行，" + item["note"]
        lines.append(text)
    for item in d["decisions"]:
        text = f"{item['code']} {item['name']}"
        if item["approved"]:
            text += f" 参考价 {item['reference_fen'] / 100:.2f} 元，限价买入 {item['limit_fen'] / 100:.2f} 元，额度 {item['budget'] / total:.2%}"
        else:
            text += " 取消，" + "、".join(item["reasons"])
        lines.append(text)
    if d["approved"] or any(p["submit"] for p in d["exits"]):
        cut = f"{cfg.MORNING_STOP[:2]}:{cfg.MORNING_STOP[2:4]}"
        lines.append(
            f"仅限 {d['date']} {cut} 前收到的晨核，开盘集合竞价结束前预挂，当日有效。错过不追，不递补，卖单未成保留待卖"
        )
        if d["approved"]:
            lines.append(
                "买入股数按可用额度除以限价向下取整到 100 股，不足一手跳过。买入当日不可卖出"
            )
        else:
            lines.append("卖出不超过实际可卖数量，不足 100 股的余股一次申报")
        lines.append("普通主板竞价单笔不超过 100 万股，以交易所和券商当日限制为准")
    if lines:
        lines.append("先核对实际持仓和既有委托，有差异暂停新增，严禁重复申报")
    return "。".join(lines) if lines else d["decision"]


def tomorrow(d):
    lines = [
        f"{p['code']} {p['name']} 待卖，次晨换算卖价"
        for p in d["account"]["positions"]
        if p["exit_reason"]
    ]
    for o in d["orders"]:
        lines.append(
            f"{o['code']} {o['name']} 待晨核，限价为次日{cfg.price_text(o['cap_bp'])}，额度 {o['budget'] / d['account']['nav']:.2%}"
        )
    if not d["orders"]:
        lines.append(d["reason"])
    if d.get("warning"):
        lines.append(d["warning"])
    return "。".join(lines)


def selection(data):
    """让执行器只转述计算好的条件与标签，无须另查行情、读飞书或自行推算。"""
    market = data["market"]
    gate = "通过" if data["market_gate"] else "未通过"
    if data["side"] == cfg.LEADER.buy:
        detail = (
            f"情绪 {market['sentiment']} 要求 ≥{cfg.SENTIMENT_MIN}，"
            f"涨停 {market['limit_up']} 家要求 ≥{cfg.LIMIT_UP_MIN}"
        )
    else:
        detail = (
            f"成交额比 {market['market_vol']:.4f} 要求 >{cfg.AMOUNT_RATIO:.2f}，"
            f"上涨 {market['advance']:.2%} 要求 >{cfg.ADVANCE_MIN:.0%}"
        )
    funnel = data["funnel_counts"]
    steps = " → ".join(
        str(funnel[k])
        for k in ("base", "allowed", "liquid", "group", "technical", "market", "final")
    )
    result = [
        f"站上前 20 日均线 {market['above20']:.2%}，按 {cfg.BREADTH_SPLIT:.0%} 分支，{detail}，市场门{gate}",
        f"基础、风险后、量价、同群、技术、市场、新买依次为 {steps}",
    ]
    if "history" in data:
        n = len(data["history"][str(data["side"])])
        ret = data["rolling_return"]
        detail = (
            f"{n}/{cfg.WINDOW} 笔"
            if ret is None
            else f"最近 {cfg.WINDOW} 笔复合收益 {ret:+.2%}"
        )
        result.append(f"本分支{detail}，通过时预留 {data['budget_bp'] / 10000:.0%}")
        if data["side"] == cfg.LEADER.buy and data.get("first_ma5") is not None:
            result.append(
                f"首名相对前五日均价 {data['first_ma5']:+.4f}%，要求 ≥{cfg.MOMENTUM_MIN:g}%"
            )
    for order in data["orders"]:
        group = order.get("group", {})
        names = "，".join(
            label + " " + (group.get(key, {}).get("name") or "未命名")
            for key, label in (
                ("concept", "概念"),
                ("etf", "ETF"),
                ("commodity", "期货"),
            )
        )
        result.append("同群标签为" + names)
    return "。".join(result)


def summary(data):
    day = data["date"]
    if data["kind"] == "closed":
        return f"{day} 非交易日，未生成计划。"
    if data["kind"] == "morning":
        return f"{day} 晨核 {data['signal_day']}。{instructions(data)}。{state(data)}。仅模型计划，无券商委托。"
    return (
        f"{day} {data['branch']}。{selection(data)}。\n{events(data)}。{state(data)}。"
        f"\n{data['next_day']} {tomorrow(data)}。{money(data['account'])}。仅模型记录。"
    )


def tables(d):
    year = d["date"][:4]
    key = d["kind"] + "_" + d["date"]
    # v4 首次运行保留 v3 同日原行，使用带版本后缀的独立行键，绝不覆盖 v3。
    if d["kind"] == "plan" and d["date"] == cfg.FIRST_RUN and d.get("rule") == cfg.RULE_PROFILE:
        key += "_v4"
    book = d["account"]
    version = [d["rule"], d["fingerprint"], d["sha256"][:16]]
    status = ["策略", "参数指纹", "档案校验"]
    if d["kind"] == "morning":
        return [
            (
                "限价晨核" + year,
                [
                    "档案",
                    "来源计划",
                    "原候选",
                    "放行情况",
                    "限价与核对动作",
                    "开盘前持仓",
                    "模型账户",
                    *status,
                ],
                [
                    key,
                    d["signal_day"],
                    d["code"],
                    d["decision"],
                    instructions(d),
                    state(d),
                    money(book),
                    *version,
                ],
            )
        ]

    def labels(field):
        return "、".join(
            item.get("group", {}).get(field, {}).get("name") or "未命名"
            for item in d["orders"]
        )

    counts = d["funnel_counts"]
    market = d["market"]
    return [
        (
            "限价计划" + year,
            [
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
                *status,
            ],
            [
                key,
                d["next_day"],
                d["branch"],
                "通过" if d["market_gate"] else "未通过",
                market["sentiment"],
                market["limit_up"],
                f"{market['advance']:.2%}",
                f"{market['above20']:.2%}",
                f"{market['market_vol']:.4f}",
                d["code"],
                d["name"],
                labels("concept"),
                labels("etf"),
                labels("commodity"),
                tomorrow(d),
                d["rule_text"],
                d["pending_count"],
                *version,
            ],
        ),
        (
            "限价漏斗" + year,
            [
                "档案",
                "分支",
                "主板基础池",
                "风险后",
                "基础量价后",
                "同群后",
                "条件后",
                "市场门后",
                "最终买单",
                "说明",
                *status,
            ],
            [
                key,
                d["branch"],
                *[
                    counts[k]
                    for k in (
                        "base",
                        "allowed",
                        "liquid",
                        "group",
                        "technical",
                        "market",
                        "final",
                    )
                ],
                d["reason"],
                *version,
            ],
        ),
        (
            "限价持仓" + year,
            [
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
                *status,
            ],
            [
                key,
                events(d),
                state(d),
                tomorrow(d),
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
                d["auction_source"],
                "模型模拟，无券商成交",
                *version,
            ],
        ),
    ]


def append(fm, token, tok, title, columns, values):
    sid = fm.ensure_tab(token, tok, title, index=1)
    width = len(columns)
    check(width == len(values) and 1 <= width <= 26, "页签字段契约错误")
    values = ["" if x is None else str(x) for x in values]

    def read():
        rows = fm.read(sid, token, tok, ncol=width, nrow=300)
        filled = [i for i, row in enumerate(rows) if any(row)]
        check(filled == list(range(len(filled))), "页签存在中间空行 " + title)
        data = [(r + [""] * width)[:width] for r in rows if any(r)]
        keys = [r[0] for r in data[1:]]
        check(
            all(keys) and len(keys) == len(set(keys)),
            "页签含重复或缺少的档案键 " + title,
        )
        return data

    before = read()
    check(not before or before[0] == columns, "已有页签表头异常，停止写入 " + title)
    existing = [r for r in before if r[0] == values[0]]
    if existing:
        check(existing == [values], "同一档案已存在冲突记录 " + title)
        return
    check(len(before) < 299, "页签容量不足 " + title)
    # 仅写目标空行。遇到中间人为留空或不连续数据时不能覆盖下方记录。
    check(read() == before, "写入前页签已变化 " + title)
    rows = [values] if before else [columns, values]
    start = len(before) + 1
    end = start + len(rows) - 1
    area = f"{sid}!A{start}:{chr(64 + width)}{end}"
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    reply = fm.api("PUT", url, tok, {"valueRange": {"range": area, "values": rows}})
    check(
        reply.get("code") == 0 and read() == [*(before or [columns]), values],
        "远端回读未通过 " + title,
    )


def publish(data):
    from scripts import feishu_merged as fm
    from scripts.feishu_projects import token as project_token

    check(
        data.get("rule") == cfg.RULE_PROFILE
        and data.get("date", "") >= cfg.FIRST_RUN
        and data.get("mode") == "model"
        and "sha256" in data
        and data.get("kind") in ("plan", "morning"),
        "仅可同步正式模型档案",
    )
    check(
        data.get("fingerprint") == cfg.FINGERPRINT
        and data["sha256"]
        == archive.hash_record({k: v for k, v in data.items() if k != "sha256"}),
        "拒绝推送摘要或参数版本不符的档案",
    )
    token = project_token("a21337")
    check(token == WORKBOOK, "A21337 专属工作簿标识不符")
    try:
        tok = fm.tenant_token()
        for table in tables(data):
            append(fm, token, tok, *table)
    except InputError:
        raise
    except Exception as exc:
        raise InputError(
            f"本地已封存，飞书核验失败 {type(exc).__name__}，仅补表可用 sync --kind {data['kind']} --date {data['date']}"
        ) from None
