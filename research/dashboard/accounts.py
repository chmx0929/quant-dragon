"""主观研究与自主策略。核心票的各重启窗口是独立账户，D01/D02 分段则连续持仓。"""

from __future__ import annotations

import json

from .model import ROOT, Book, close, load_json, read_csv, trade
from .core_prices import Quotes, inventory

CORE = "artifacts/subjective/roles_20261213"
IDEAS = "research/subjective/README.md"
ROLES = "research/subjective/CORE_METHOD.md"
TAGS = {
    "friday": "周五短持",
    "frozen": "冻结首名",
    "balanced": "主表均衡",
    "annual": "周二低吸",
    "wave": "合表综合第一",
    "return": "主表累计最高",
    "win": "双源胜率最高",
}
SOURCES = {"sw": "申万二级", "fine": "细分行业"}
PERIODS = {
    "long": "连续全期",
    "short": "47 日重启",
    "review": "2026 重启",
    "select": "2025 筛选",
    "train": "2022–2024 开发",
}
AXES = {
    "event": "板块行情",
    "role": "核心角色",
    "age": "确认日龄",
    "entry": "入场条件",
    "rank": "排序优先",
    "market": "市场过滤",
    "day": "收盘发信号",
    "limit": "开盘上限",
    "cool": "卖后复入",
    "slots": "最多仓数",
    "exit": "收盘卖点",
}
CAUSES = {
    "expiry": "到期",
    "sector": "板块触发",
    "wave": "新行情",
    "stop": "止损",
    "target": "止盈",
    "eligibility": "资格变化",
    "mark": "期末持仓",
    "time": "到期",
    "open": "持有",
    "profit": "止盈",
    "loss": "止损",
    "next": "隔夜",
}


def add_core(book):
    quotes = Quotes(CORE)
    focus = {
        (r["strategy"], r["source"], r["period"]): r
        for r in read_csv(CORE + "/focus.csv")
    }
    for tag, label in TAGS.items():
        for src, name in SOURCES.items():
            for period, span in PERIODS.items():
                r = focus[tag, src, period]
                folder = "winner" if tag == "frozen" else "descriptive/" + tag
                base = f"{CORE}/{folder}/{src}/{period}/"
                fills, nav = read_csv(base + "trades.csv"), read_csv(base + "nav.csv")
                rows = []
                for t in fills:
                    if t["confirmed"] > t["signal"]:
                        raise ValueError("核心票早于角色确认日")
                    sell, ratio = quotes.verify_fill(t)
                    info = (
                        f"{t['role']} · 板块行情 {t['wave_start']} 至 {t['wave_end']} · 确认 {t['confirmed']} · 已过 {t['age_at_signal']} 日"
                        f" · {'卖出' if sell is not None else '估值'}与买入复权因子比 {ratio:.8f}"
                    )
                    if t["exit_signal"]:
                        info += " · 卖出信号 " + t["exit_signal"]
                    rows.append(
                        trade(
                            t["code"],
                            t["entry"],
                            t["exit"],
                            t["ret"] if t["exit"] else None,
                            t["name"],
                            t["signal"],
                            CAUSES[t["reason"]],
                            t["open"],
                            sell,
                            info,
                            None if t["exit"] else t["ret"],
                            "09:30",
                            "09:30" if t["exit"] else "",
                        )
                    )
                values = [float(x["nav"]) for x in nav]
                for x, value in zip(nav, values):
                    close(
                        float(x["cash"]) + float(x["marked"]),
                        value,
                        "核心票现金及持仓",
                        1e-8,
                    )
                close(values[0], 1, "重启账户初值")
                frozen = tag == "frozen"
                note = (
                    "冻结首名未通过 2026 复核。"
                    if frozen
                    else "看过全期后选出的历史方案，尚无独立验证。"
                )
                note += "票库只在收盘后更新，下一交易日开盘严格低于上限才成交。"
                if period != "long":
                    note += "此窗口从空仓独立重启。"
                book.profile(
                    f"core-{tag}-{src}-{period}",
                    "core",
                    f"{label} · {name} · {span}",
                    family="核心票库",
                    tag=tag,
                    source=src,
                    period=period,
                    strategy=label,
                    status="未通过" if frozen else "事后筛选",
                    rules={x: r[x] for x in AXES.values()},
                    note=note,
                    cost="零费用 · 分数份额 · 不限资金规模",
                    files=[
                        base + "nav.csv",
                        base + "trades.csv",
                        CORE + "/dashboard.html",
                        ROLES,
                        "research/subjective/CORE_RESULTS.md",
                        CORE + "/focus.csv",
                        quotes.panel,
                        quotes.source,
                    ],
                    rows=rows,
                    dates=[x["date"] for x in nav],
                    nav=values,
                    expected=dict(
                        n=r["closed"],
                        win=r["win"],
                        dd=r["dd"],
                        total=r["total"],
                        open=r["open"],
                    ),
                    price="买卖均为原始开盘价 · 按复权因子比值计收益",
                    inventory=inventory(nav, fills),
                    exposure=float(r["exposure"]),
                    blocks=[
                        int(float(r[x])) for x in ("blocked_buys", "blocked_sells")
                    ],
                )
    if len(focus) != len(TAGS) * len(SOURCES) * len(PERIODS):
        raise ValueError("核心票账户清单变化，请更新标签")


def user_trade(t):
    signal = t.get("signal") or {}
    pending = t.get("pending_exit") or {}
    why = (
        json.dumps(pending.get("reasons"), ensure_ascii=False)
        if pending.get("reasons")
        else ""
    )
    return trade(
        t["code"],
        t["entry"],
        t.get("exit"),
        t.get("net_pct"),
        "主观试验",
        signal.get("date"),
        why,
        t["price"],
        t.get("exit_price"),
        f"{t['shares']} 股",
        time="09:30",
        sold="09:30" if t.get("exit") else "",
    )


def add_ideas(book):
    # 仅导入主观研究引擎已落盘的输出，手录的任意备注、原文和账户信息均不导出。
    for file in sorted((ROOT / "artifacts/subjective").glob("*/result.json")):
        v = load_json(file)
        if not {"idea", "daily", "trades", "periods", "idea_sha256"} <= v.keys():
            continue
        r, idea = v["periods"]["all"], v["idea"]
        if idea["end"] > "20261231":
            continue
        rows = [user_trade(t) for t in v["trades"]]
        if v.get("open_position"):
            rows.append(user_trade(v["open_position"]))
        demo = {"demo_manual": "手选日期与股票", "demo_screen": "固定名单条件筛选"}.get(
            idea["id"]
        )
        rules = {
            "录入方式": "手选" if "signals" in idea else "条件筛选",
            "本金": f"{idea['capital']:,.0f} 元",
            "最长持有": f"{idea['hold_days']} 日",
        }
        for label, field in [
            ("条件", "entry_all"),
            ("排序", "rank"),
            ("退出", "exit_any"),
        ]:
            if field in idea:
                rules[label] = json.dumps(idea[field], ensure_ascii=False)
        book.profile(
            "idea-" + file.parent.name,
            "core",
            demo or str(idea["id"]),
            family="主观试验",
            rules=rules,
            status="示例" if demo else "探索",
            note="仅演示主观研究流程，不据此评估选股能力。"
            if demo
            else "手选日期及候选池可能包含事后判断。",
            cost=f"按笔计费 · 单边滑点 {100 * v['costs']['SLIPPAGE']:.2f}%",
            files=[file, IDEAS],
            rows=rows,
            dates=[t["date"] for t in v["daily"]],
            nav=[t["equity"] / idea["capital"] for t in v["daily"]],
            expected=dict(
                n=r["closed"], win=r["win_pct"], total=r["net_pct"], dd=r["dd_pct"]
            ),
            price="原始开盘价 · 单笔以含费买入额为分母",
        )


STRATEGIES = {
    "panic": "普跌急挫",
    "repair": "市场修复",
    "quiet": "低波缩量",
    "trend": "趋势回调",
    "micro": "低市值",
    "breadth": "低市值与广度",
    "discount": "低市值缩量",
    "both": "广度与缩量",
}
STAGE = {"verify": "全期复核", "select": "截至筛选期", "develop": "开发期"}


def autonomous_trade(t):
    return trade(
        t["code"],
        t["entry"],
        t.get("exit"),
        t.get("net_pct"),
        "单仓",
        t["signal"],
        CAUSES.get(t.get("trigger"), t.get("trigger", "")),
        t["entry_px"],
        t.get("exit_px"),
        f"{t['shares']} 股 · 限价 {t['cap']:g} · 递延 {t.get('deferred', 0)} 日",
        None if t.get("exit") else (t["mark"] / t["cost"] - 1) * 100,
        "09:30",
        "09:30" if t.get("exit") else "",
    )


def add_discovery(book):
    # 只展示各候选实际推进到的阶段，未入围的候选不追加 2026 年回测。
    for group in ("D01", "D02"):
        folder = ROOT / "artifacts/discovery" / group
        for stage, period in STAGE.items():
            source = folder / stage / "result.json"
            summary = load_json(source)
            for file in sorted(
                source.parent.glob("*.json"),
                key=lambda p: (p.stem == "double_slippage", p.stem),
            ):
                if file.stem == "result":
                    continue
                double = file.stem == "double_slippage"
                name = summary["selected"] if double else file.stem
                entry, hold = name.split("-")
                data = load_json(file)
                rows = [autonomous_trade(t) for t in data["trades"]]
                if data["position"]:
                    rows.append(autonomous_trade(data["position"]))
                exit_ = {
                    "1": "次日可卖开盘",
                    "4": "盈 3% / 亏 5% / 4 个收盘",
                    "10": "盈 5% / 亏 5% / 10 个收盘",
                }[hold]
                expected = {}
                if stage == "verify" or stage == "develop":
                    full = (
                        summary["double_slippage" if double else "full"]
                        if stage == "verify"
                        else summary["period"][name]
                    )
                    expected = dict(
                        n=full["n"],
                        win=full["win_pct"],
                        total=full["net_pct"],
                        dd=full["drawdown_pct"],
                    )
                book.profile(
                    f"{group.lower()}-{stage}-{file.stem}",
                    "discovery",
                    f"{group} {STRATEGIES[entry]} · {hold} 日 · "
                    + ("双倍滑点" if double else period),
                    family=group,
                    status="压力测试"
                    if double
                    else "未通过"
                    if stage == "verify"
                    else "分期研究",
                    files=[
                        file,
                        source,
                        "artifacts/discovery/REPORT.md",
                        "research/discovery/README.md",
                    ],
                    rows=rows,
                    dates=data["days"],
                    nav=[v / data["initial"] for v in data["equity"]],
                    rules={
                        "组合": name,
                        "买点": STRATEGIES[entry],
                        "初始": "4 万元 · 单仓 · 100 股整数手",
                        "开仓": "仅首选 · 开盘低于参考价 103% 限价",
                        "退出条件": exit_,
                        "卖出": "最早买入次日 · 受限顺延",
                        "账户窗口": period,
                    },
                    note="D01、D02 锁定方案均未通过。开发、筛选和复核连续持仓，筛选窗口含开发期的历史。",
                    cost="逐笔含费 · 单边滑点 " + ("0.30%" if double else "0.15%"),
                    price="原始开盘价 · 单笔以含费买入额为分母",
                    expected=expected,
                )


def add(book: Book):
    add_core(book)
    add_ideas(book)
    add_discovery(book)
