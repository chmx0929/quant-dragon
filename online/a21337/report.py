"""v4 历史表格和共用飞书接口。GH45 的计划、持仓与晨核由 gh45.report 生成。"""

from __future__ import annotations


from config import a21337 as cfg
from . import archive, funnel, portfolio as pf, provider as src
from .provider import check, InputError

WORKBOOK = "KSo6s49NphYpxAtNn1ScT0whncc"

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
    if (
        d["kind"] == "plan"
        and d["date"] == cfg.FIRST_RUN
        and d.get("rule") == cfg.RULE_PROFILE
    ):
        key += "_v4"
    return key


def _funnel_constraints(d, key, counts):
    """条件和得分单位与 model.build、_rank_parts 一致。无首名时不呈现门前试算。"""
    leg = cfg.BRANCHES[d["side"]]
    market = d["market"]
    leader = leg == cfg.LEADER
    if key == "branch":
        return (
            f"主板站上前20日复权均价占比 {market['above20']:.2%}，≥{cfg.BREADTH_SPLIT:.0%} 走高相关领涨，"
            f"<{cfg.BREADTH_SPLIT:.0%} 走平台突破"
        )
    if key == "base":
        return (
            f"沪深主板，上市满 {cfg.LISTED_MIN_DAYS} 个交易日，非 ST、非退市整理，"
            "开盘未停牌，日行情、复权收益和涨跌停边界有效"
        )
    if key == "allowed":
        return (
            f"按收盘已知信息剔除在查、历史调查待核、限售待核及解禁风险，"
            f"解禁预警从 T 次一自然日至下一交易日后 {cfg.UNLOCK_DAYS} 个自然日，含两端"
        )
    if key == "liquid":
        price = ">2元" if leader else "≥3元"
        return (
            f"成交额≥{leg.min_amount:g}亿元，收盘价{price}，−9.8%<当日涨幅<9.8%，"
            "5日及20日涨幅、日内涨幅和成交额比有效"
        )
    if key == "group":
        text = "同群截至 T−1，T 日至少2名基础池有效同伴，当日平均涨幅>0，上涨比例≥50%"
        if leader:
            text += "，平均相关≥0.50，同伴3日平均涨幅>0"
        return text
    if key == "technical":
        common = (
            f"当日涨幅>{leg.min_gain:g}%，收盘位置>{leg.min_location:.0%}，"
            f"T−1相对T−5复权涨幅<{leg.max_prev:g}%，得分有效，"
        )
        if leader:
            return common + "收盘相对开盘涨幅>1%，复权收盘高于前5日复权均价"
        return common + (
            "成交额÷前5日平均成交额>1.1，复权收盘突破前10日复权最高价，"
            "相对前5日复权均价涨幅>1%"
        )
    if key == "market":
        if leader:
            return (
                f"全市场情绪≥{cfg.SENTIMENT_MIN} 且涨停≥{cfg.LIMIT_UP_MIN} 家，"
                f"本日情绪 {market['sentiment']}、涨停 {market['limit_up']} 家"
            )
        return (
            f"主板成交额÷前10日均额>{cfg.AMOUNT_RATIO:.2f} 且上涨占比>{cfg.ADVANCE_MIN:.0%}，"
            f"本日 {market['market_vol']:.4f} / {market['advance']:.2%}"
        )
    if key == "ranking":
        if leader:
            formula = (
                "2×收盘位置 + min(成交额÷前5日平均成交额,4) + 0.35×日内涨幅"
                " + 2×平均相关 + 同伴上涨比例 + 0.2×同伴当日平均涨幅"
            )
        else:
            formula = (
                "−个股5日涨幅 + 0.75×当日涨幅 + 收盘位置 + 同伴5日平均涨幅"
                " + 0.2×同伴20日平均涨幅（同伴两项缺值各按0计）"
            )
        return f"只对通过市场门的候选取最高分，同分按代码升序，不递补。{formula}"
    if key == "momentum":
        if not leader:
            return "平台突破不设领涨首名动量门槛，沿用排序结果"
        rule = f"仅复核第1名，100×(T复权收盘÷前5日复权收盘均价−1)≥{cfg.MOMENTUM_MIN:g}%，不足或缺失不递补"
        if not counts["ranking"]:
            return rule
        ma = d["first_ma5"]
        return rule + (f"，本日 {ma:+.4f}%" if ma is not None else "，本日缺值")
    check(key == "final", "未知漏斗层")
    return (
        "上一层保留首名，收盘空仓，无价格冲突，策略启用且预算可用。"
        "仅生成次晨待核计划，不代表放行或成交"
    )


def funnel_rows(d):
    """基准日是信号日 T。每一层只列本层的变化，最后非零层才显示股票。"""
    counts = funnel.validate(d)
    if d.get("sha256") == cfg.FIRST_RUN_SHA:
        last, stocks = funnel.first_run_stocks(src.CACHE)
        funnel.validate_stocks(counts, last, stocks, "", "")
    else:
        last, stocks = d["funnel_last"], d["funnel_stocks"]
    baseline = d.get("signal_day", d["date"])
    check(baseline == d["date"], "漏斗基准日与收盘日期不一致")
    rows = [
        [
            baseline,
            "分支判断",
            _funnel_constraints(d, "branch", counts),
            "—",
            "—",
            "—",
            f"本日 {d['branch']}",
        ]
    ]
    previous = None
    gate = d["market_gate"]
    no_top = "市场门未通过，无排序候选" if not gate else "无合格候选"
    for key, label in funnel.LABELS.items():
        count = counts[key]
        removed = "—" if previous is None else str(previous - count)
        note = ""
        if key == "allowed" and "risk_count" in d:
            note = f"风险名单 {d['risk_count']} 只，待核事件 {d['pending_count']} 项，剔除数仅计基础池内证券"
        elif key == "market":
            note = "市场门通过" if gate else "市场门未通过"
        elif key == "ranking":
            note = f"第1名得分 {d['top_score']:.6f}" if count else no_top
        elif key == "momentum":
            if not counts["ranking"]:
                note = no_top + "，未复核"
            elif d["side"] != cfg.LEADER.buy:
                note = "不适用（仅高相关领涨）"
            elif count:
                note = "首名动量通过"
            else:
                note = "首名动量不足或缺值，不递补"
        elif key == "final":
            note = d["reason"]
        if key == last:
            note = "最后非0层" + ("，" + note if note else "")
        listed = "、".join(stocks) if key == last else "—"
        rows.append(
            [
                baseline,
                label,
                _funnel_constraints(d, key, counts),
                str(count),
                removed,
                listed,
                note or "—",
            ]
        )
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


def execution_evidence(d):
    """保留数据源名称，同时指出这笔模型成交实际采用了何种估价。"""
    fills = [
        pf.fill_basis(e) for e in d["events"] if e["kind"] in ("模型买入", "模型卖出")
    ]
    return "，".join([d["auction_source"], *fills])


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
            f"仅限 {d['date']} {cut} 前完成飞书写入回读和本地回执确认并收到的晨核，"
            "单看表内放行不能申报。开盘集合竞价结束前预挂，当日有效。错过不追，不递补，卖单未成保留待卖"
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
    positions = d["account"]["positions"]
    lines = [
        f"{p['code']} {p['name']} "
        + ("待卖，次晨换算卖价" if p["exit_reason"] else "继续持有，按原分支跟踪")
        for p in positions
    ]
    for o in d["orders"]:
        lines.append(
            f"{o['code']} {o['name']} 待晨核，限价为次日{cfg.price_text(o['cap_bp'])}，额度 {o['budget'] / d['account']['nav']:.2%}"
        )
    if not d["orders"] and not positions:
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
    counts = funnel.layers(data)
    steps = " → ".join(str(n) for n in counts.values())
    result = [
        f"站上前 20 日均线 {market['above20']:.2%}，按 {cfg.BREADTH_SPLIT:.0%} 分支，{detail}，市场门{gate}",
        f"基础、风险后、量价、同群、条件、市场门、排序、动量、新买依次为 {steps}",
    ]
    if "history" in data:
        n = len(data["history"][str(data["side"])])
        ret = data["rolling_return"]
        detail = (
            f"{n}/{cfg.WINDOW} 笔"
            if ret is None
            else f"最近 {cfg.WINDOW} 笔复合收益 {ret:+.2%}"
        )
        result.append(
            f"本分支{detail}，新买预算比例 {data['budget_bp'] / 10000:.0%}"
            if data["orders"]
            else f"本分支{detail}，本日不新增预留"
        )
        if (
            counts["ranking"]
            and data["side"] == cfg.LEADER.buy
            and data.get("first_ma5") is not None
        ):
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
                execution_evidence(d),
                "模型模拟，无券商成交",
                *version,
            ],
        ),
    ]


def append_latest(
    fm, token, tok, title, columns, values, *, labels=None, previous_rows=None
):
    """选股漏斗只保留最新基准日：新日期整页替换，同日同内容幂等。"""
    check(columns == FUNNEL_COLUMNS, "漏斗字段契约错误")
    width = len(columns)
    row_list = [["" if x is None else str(x) for x in row] for row in values]
    check(
        bool(row_list)
        and all(len(row) == width for row in row_list)
        and 1 <= width <= 26,
        "页签字段契约错误",
    )
    new_date = row_list[0][0]
    src.date(new_date)
    check(
        title == "限价漏斗" + new_date[:4]
        and all(row[0] == new_date for row in row_list),
        "漏斗年份或基准日不一致",
    )
    check(
        [row[1] for row in row_list]
        == ["分支判断", *(labels or funnel.LABELS).values()],
        "漏斗缺层或顺序错误",
    )
    sid = fm.ensure_tab(token, tok, title, index=1)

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
        src.date(old_date)
        check(old_date[:4] == new_date[:4], "漏斗已有日期与页签年份不一致")
        if new_date < old_date:
            return  # 只保留最新基准日；旧日补表不能覆盖新一期漏斗
        if new_date == old_date:
            if before[1:] == row_list:
                return
            # 仅放行 GH45 首次切换时，与 18 日已核验 v4 原件逐格相等的同日漏斗。
            check(
                new_date == "20261218"
                and previous_rows is not None
                and before[1:] == previous_rows
                and labels is not None,
                "同一基准日漏斗已存在冲突记录 " + title,
            )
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
    width = len(columns)
    row = ["" if x is None else str(x) for x in values]
    row_list = [row]
    check(
        len(row) == width
        and 1 <= width <= 26
        and not any(isinstance(x, (tuple, list)) for x in values),
        "页签字段契约错误",
    )
    # 历史页必须逐日、单行追加。漏斗是唯一的整页换期例外。
    check(row[0] and row[0] == row[0].strip(), "档案页必须有唯一非空行键")
    check(
        title[:-4] in ("限价晨核", "限价计划", "限价持仓")
        and title[-4:].isascii()
        and title[-4:].isdigit(),
        "禁止向非任务页追加",
    )
    sid = fm.ensure_tab(token, tok, title, index=1)

    def read():
        rows = fm.read(sid, token, tok, ncol=width, nrow=300)
        filled = [i for i, row in enumerate(rows) if any(row)]
        check(filled == list(range(len(filled))), "页签存在中间空行 " + title)
        data = [(r + [""] * width)[:width] for r in rows if any(r)]
        keys = [r[0].strip() for r in data[1:]]
        check(
            all(keys)
            and len(keys) == len(set(keys))
            and all(row[0] == key for row, key in zip(data[1:], keys)),
            "页签含重复或缺少的档案键 " + title,
        )
        return data

    before = read()
    check(not before or before[0] == columns, "已有页签表头异常，停止写入 " + title)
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
    check(
        src.LIVE.resolve() != (src.ROOT / "data/live/a21337").resolve(),
        "v4 已归档，禁止同步旧版正式账",
    )
    from scripts import feishu_merged as fm
    from scripts.feishu_projects import token as project_token

    check(
        data.get("rule") == cfg.RULE_PROFILE
        and (
            data.get("date", "") >= cfg.EFFECTIVE
            or (data.get("kind") == "plan" and data.get("date") == cfg.FIRST_RUN)
        )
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
    # 不允许凭一份自行计算过摘要的对象写表。正式封存只能从活跃目录逐字段核实。
    check(
        data == archive.read(src.LIVE, data["kind"], data["date"]),
        "推送内容与本机正式封存不符",
    )
    outgoing = tables(data)
    if data["kind"] == "plan":
        plan, layers, holdings = outgoing
        # 漏斗失败不能阻断日终持仓。旧日补表即使在空页上也不能重新建立旧期漏斗。
        outgoing = [plan, holdings]
        if not any(
            path.stem[-8:-4] == data["date"][:4] and path.stem[-8:] > data["date"]
            for path in archive.files(src.LIVE, "plan")
        ):
            outgoing.append(layers)
    token = project_token("a21337")
    check(token == WORKBOOK, "A21337 专属工作簿标识不符")
    try:
        tok = fm.tenant_token()
        for table in outgoing:
            append(fm, token, tok, *table)
    except InputError:
        raise
    except Exception as exc:
        raise InputError(
            f"本地已封存，飞书核验失败 {type(exc).__name__}，仅补表可用 sync --kind {data['kind']} --date {data['date']}"
        ) from None
