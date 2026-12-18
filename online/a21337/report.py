"""限价计划、晨核和持仓报告。只向 A21337 专属工作簿追加，同日复跑必须是原记录。"""

from __future__ import annotations

import json
from pathlib import Path

from config import a21337 as cfg
from . import archive
from .provider import check, InputError

WORKBOOK = "EnCLsqYW9hzwGjtXLzAc2Hfjn5e"

FUNNEL_COLUMNS = [
    "基准日",
    "层级",
    "约束条件",
    "剩余股票数",
    "剔除股票数",
    "对应股票",
    "说明",
]


def record_key(d):
    key = d["kind"] + "_" + d["date"]
    # v4 首次运行保留 v3 同日原行，使用带版本后缀的独立行键，绝不覆盖 v3。
    if d["kind"] == "plan" and d["date"] == cfg.FIRST_RUN and d.get("rule") == cfg.RULE_PROFILE:
        key += "_v4"
    return key


def _funnel_stocks(d):
    """返回最后一个非 0 层的股票。旧首跑档案无该字段时读本机只读旁证。"""
    if d.get("funnel_stocks"):
        return list(d["funnel_stocks"]), d.get("funnel_last")
    if d.get("date") == cfg.FIRST_RUN and d.get("rule") == cfg.RULE_PROFILE:
        path = (
            Path(__file__).resolve().parents[2]
            / "data/a21337/snapshot" / d["date"] / "funnel_v4.json"
        )
        if path.is_file():
            data = json.loads(path.read_bytes())
            return list(data.get("stocks", [])), data.get("last")
    return [], d.get("funnel_last")


def _funnel_constraints(d, key):
    leg = cfg.BRANCHES.get(d.get("side"))
    if leg is None:
        leg = next((x for x in cfg.BRANCHES.values() if x.name == d.get("branch")), cfg.LEADER)
    market = d.get("market", {}) or {}
    leader = leg == cfg.LEADER
    if key == "branch":
        above = market.get("above20")
        value = f"{above:.2%}" if isinstance(above, (int, float)) else "—"
        return (
            f"主板站上前20日均线占比 {value}；≥{cfg.BREADTH_SPLIT:.0%} 走高相关领涨，"
            f"<{cfg.BREADTH_SPLIT:.0%} 走平台突破；当前分支：{d.get('branch', '—')}"
        )
    if key == "base":
        return f"沪深主板；上市满 {cfg.LISTED_MIN_DAYS} 个交易日；非 ST、非退市整理；有效价格及涨跌停边界"
    if key == "allowed":
        extra = ""
        if d.get("risk_count") is not None or d.get("pending_count") is not None:
            extra = f"（风险核验 {d.get('risk_count', '—')} 项，待核 {d.get('pending_count', '—')} 项）"
        return (
            "排名前剔除在查、历史调查待核、"
            f"未来 {cfg.UNLOCK_DAYS} 个自然日解禁及隔夜新增风险{extra}"
        )
    if key == "liquid":
        price = ">2元" if leader else "≥3元"
        return (
            f"成交额≥{leg.min_amount:g}亿元、股价{price}、"
            "-9.8%<当日涨幅<9.8%、量价字段完整"
        )
    if key == "group":
        text = "同群有效（≥2名有效同伴）；同伴当日平均涨幅>0；同伴上涨比例≥50%"
        if leader:
            text += "；平均相关≥0.50；群近3日平均涨幅>0"
        return text
    if key == "technical":
        if leader:
            return (
                f"当日涨幅>{leg.min_gain:g}%；收盘位置>{leg.min_location:.0%}；"
                f"前段涨幅（前5日）<{leg.max_prev:g}%；日内涨幅>1%；站上5日均线；按得分取第一"
            )
        return (
            f"当日涨幅>{leg.min_gain:g}%；收盘位置>{leg.min_location:.0%}；"
            "5日成交额比>1.1；突破前10日最高价；较前5日均价高>1%；"
            f"前段涨幅<{leg.max_prev:g}%；按得分取第一"
        )
    if key == "market":
        if leader:
            return (
                f"情绪≥{cfg.SENTIMENT_MIN} 且 涨停≥{cfg.LIMIT_UP_MIN} 家；"
                f"本日情绪 {market.get('sentiment', '—')}、涨停 {market.get('limit_up', '—')} 家"
                f" → {'通过' if d.get('market_gate') else '未通过'}"
            )
        vol = market.get("market_vol")
        adv = market.get("advance")
        text = f"主板成交额比>{cfg.AMOUNT_RATIO:.2f} 且 上涨占比>{cfg.ADVANCE_MIN:.0%}；本日"
        text += f" {vol:.4f}" if isinstance(vol, (int, float)) else " —"
        text += f" / {adv:.2%}" if isinstance(adv, (int, float)) else " / —"
        text += f" → {'通过' if d.get('market_gate') else '未通过'}"
        return text
    if key == "ranking":
        if leader:
            formula = (
                "2×收盘位置 + min(量比,4) + 0.35×日内涨幅 + 2×平均相关"
                " + 同伴上涨比例 + 0.2×同伴日均涨幅"
            )
        else:
            formula = (
                "-前5日涨幅 + 0.75×当日涨幅 + 收盘位置"
                " + 近5日群均涨幅 + 0.2×近20日群均涨幅"
            )
        return f"按既定公式打分，只取第1名（{formula}）；同分按代码升序；不递补"
    if key == "momentum":
        if not leader:
            return "不适用（仅高相关领涨设5%动量门槛）；平台突破无此门槛"
        ma5 = d.get("first_ma5")
        actual = f"{ma5:+.4f}%" if isinstance(ma5, (int, float)) else "缺值"
        return (
            f"仅复核排序第1名：100×(T复权收盘÷mean(T−5…T−1复权收盘)−1)≥{cfg.MOMENTUM_MIN:g}%；"
            f"本日 {actual}；不足或缺失→空仓，不递补"
        )
    if key == "final":
        text = "市场门通过；收盘空仓；无价格冲突；首名存在；预算>0；策略 active；只买第一名"
        if leader:
            ma5 = d.get("first_ma5")
            actual = f"{ma5:+.4f}%" if isinstance(ma5, (int, float)) else "缺值"
            text = (
                text.replace("；预算>0", f"；首名相对前五日均价≥{cfg.MOMENTUM_MIN:g}%（本日 {actual}）；预算>0")
            )
        return text
    return "—"


def funnel_rows(d):
    """当前版本选股漏斗：每行一层，注明约束，最后非 0 层列出股票。"""
    counts = d.get("funnel_counts", {}) or {}
    stocks, last = _funnel_stocks(d)
    keys = [
        "base", "allowed", "liquid", "group", "technical", "market",
        "ranking", "momentum", "final",
    ]
    labels = {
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
    gate = bool(d.get("market_gate"))
    leader = d.get("branch") == cfg.LEADER.name
    ranking = int(d.get("funnel_ranking", 1 if int(counts.get("market", 0)) > 0 else 0))
    if "funnel_momentum" in d:
        momentum = int(d["funnel_momentum"])
    else:
        ma5 = d.get("first_ma5")
        passed = (not leader) or (isinstance(ma5, (int, float)) and ma5 >= cfg.MOMENTUM_MIN)
        momentum = int(ranking and passed)
    layer_counts = {**counts, "ranking": ranking, "momentum": momentum}
    if last is None:
        last = next((k for k in reversed(keys) if layer_counts.get(k, 0) > 0), None)
    previous = None
    rows = []
    rows.append([
        d["date"],
        "分支判断",
        _funnel_constraints(d, "branch"),
        "—",
        "—",
        "—",
        f"按 {cfg.BREADTH_SPLIT:.0%} 分支选择；本日 {d.get('branch', '—')}",
    ])
    for i, key in enumerate(keys, 1):
        count = int(layer_counts.get(key, 0))
        removed = "—" if key == "base" or previous is None else str(previous - count)
        note = "—"
        if key == "market":
            note = "市场门通过" if d.get("market_gate") else "市场门未通过"
        elif key == "ranking":
            note = "—" if count else ("市场门未通过，无排序候选" if not gate else "无合格候选")
        elif key == "momentum":
            if not gate:
                note = "市场门未通过，无排序候选"
            elif not leader:
                note = "不适用（仅高相关领涨）"
            elif not d.get("momentum_pass", momentum > 0):
                note = "首名动量不足，空仓（不递补）"
        elif key == "final":
            note = d.get("reason") or "—"
        if key == last:
            note = "最后非0层" + ("；" + note if note != "—" else "")
        listed = "、".join(stocks) if key == last and stocks else "—"
        rows.append([
            d["date"],
            labels[key],
            _funnel_constraints(d, key),
            str(count),
            removed,
            listed,
            note,
        ])
        previous = count
    return rows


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
    key = record_key(d)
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
            FUNNEL_COLUMNS,
            funnel_rows(d),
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


def append_latest(fm, token, tok, title, columns, values):
    """选股漏斗只保留最新基准日：新日期整页替换，同日同内容幂等。"""
    check(columns == FUNNEL_COLUMNS, "漏斗字段契约错误")
    sid = fm.ensure_tab(token, tok, title, index=1)
    width = len(columns)
    row_list = [["" if x is None else str(x) for x in row] for row in values]
    check(
        bool(row_list) and all(len(row) == width for row in row_list) and 1 <= width <= 26,
        "页签字段契约错误",
    )
    new_date = row_list[0][0]
    check(all(row[0] == new_date for row in row_list), "漏斗基准日不一致")

    def read():
        rows = fm.read(sid, token, tok, ncol=width, nrow=300)
        filled = [i for i, row in enumerate(rows) if any(row)]
        check(filled == list(range(len(filled))), "页签存在中间空行 " + title)
        data = [(r + [""] * width)[:width] for r in rows if any(r)]
        dates = {r[0] for r in data[1:]}
        check(len(dates) <= 1, "漏斗存在多个基准日 " + title)
        return data

    before = read()
    check(not before or before[0] == columns, "已有页签表头异常，停止写入 " + title)
    if len(before) > 1:
        old_date = before[1][0]
        if new_date < old_date:
            return  # 只保留最新基准日；旧日补表不能覆盖新一期漏斗
        if new_date == old_date:
            check(before[1:] == row_list, "同一基准日漏斗已存在冲突记录 " + title)
            return
    check(read() == before, "写入前页签已变化 " + title)
    rows = [columns, *row_list]
    rows += [[""] * width] * max(0, len(before) - len(rows))
    area = f"{sid}!A1:{chr(64 + width)}{len(rows)}"
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    reply = fm.api("PUT", url, tok, {"valueRange": {"range": area, "values": rows}})
    check(
        reply.get("code") == 0 and read() == [columns, *row_list],
        "远端回读未通过 " + title,
    )


def append(fm, token, tok, title, columns, values):
    if columns == FUNNEL_COLUMNS:
        return append_latest(fm, token, tok, title, columns, values)
    sid = fm.ensure_tab(token, tok, title, index=1)
    width = len(columns)
    multi = bool(values) and isinstance(values[0], (list, tuple))
    row_list = (
        [["" if x is None else str(x) for x in row] for row in values]
        if multi
        else [["" if x is None else str(x) for x in values]]
    )
    check(
        bool(row_list) and all(len(row) == width for row in row_list) and 1 <= width <= 26,
        "页签字段契约错误",
    )
    key_columns = (0, 1) if multi and width >= 2 else (0,)

    def read():
        rows = fm.read(sid, token, tok, ncol=width, nrow=300)
        filled = [i for i, row in enumerate(rows) if any(row)]
        check(filled == list(range(len(filled))), "页签存在中间空行 " + title)
        data = [(r + [""] * width)[:width] for r in rows if any(r)]
        keys = [tuple(r[i] for i in key_columns) for r in data[1:]]
        check(
            all(keys) and len(keys) == len(set(keys)),
            "页签含重复或缺少的档案键 " + title,
        )
        return data

    before = read()
    check(not before or before[0] == columns, "已有页签表头异常，停止写入 " + title)
    # 多行漏斗以“档案”分组比较；单行表仍以第 1 列键比较。
    first_key = row_list[0][0]
    existing = [r for r in before if r[0] == first_key]
    if existing:
        check(existing == row_list, "同一档案已存在冲突记录 " + title)
        return
    check(len(before) + len(row_list) <= 299, "页签容量不足 " + title)
    # 仅写目标空行。遇到中间人为留空或不连续数据时不能覆盖下方记录。
    check(read() == before, "写入前页签已变化 " + title)
    rows = row_list if before else [columns, *row_list]
    start = len(before) + 1
    end = start + len(rows) - 1
    area = f"{sid}!A{start}:{chr(64 + width)}{end}"
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    reply = fm.api("PUT", url, tok, {"valueRange": {"range": area, "values": rows}})
    check(
        reply.get("code") == 0 and read() == [*(before or [columns]), *row_list],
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
