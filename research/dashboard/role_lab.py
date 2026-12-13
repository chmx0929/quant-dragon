"""同一交易日历和往返费用的角色研究。读取已留档账户，不在看板重新搜索参数。"""

from __future__ import annotations

import math
from research.p01.roles import labels

from .accounts import CORE, CAUSES
from .core_prices import Quotes
from .model import ROOT, close, trade, read_csv, load_json, number

LAB = "artifacts/role_lab_20261213/verified"
INDEP = LAB + "/diagnostics"
MIX = LAB + "/interaction"
FINE = MIX + "/frontier"
NOTES = [
    "research/p01/roles/README.md",
    "research/concept_roles/rotation/README.md",
    "research/p01/roles/FILTERS.md",
    "research/p01/roles/EFFECTS.md",
]
NAMES = {"peer": "价格联动", "theme": "主题代理"}
PRICE_NOTE = "按原价和涨跌停边界判成交，两端取各自复权因子"
FEE = "往返 0.36908% · 含滑点 · 无本金上限"
STAGES = {
    "full": ("全期", ""),
    "reset-review": ("2026 重启", "/review"),
    "reset-short": ("47 日重启", "/short"),
}
SELLS = {
    0: "原卖点",
    1: "龙头都未封",
    2: "龙头昨封今断",
    3: "龙头触板未封",
    6: "弹性走弱",
    7: "小弟走弱",
    8: "原卖点加跟随弱",
    10: "跟随刚转弱",
    16: "强势时暂缓",
    19: "跟随弱替代普通卖点",
    39: "仅回撤和到期",
}


def transaction(t, quotes, rate):
    """核查原价、两端复权比例和净收益，不把受阻买单、期末持仓和退市损失混算。"""
    e = quotes.days[t["entry"]]
    j = quotes.codes[t["code"]]
    confirm = t.get("group_date") if "group_date" in t else t.get("confirmed", "")
    if (confirm and confirm > t["signal"]) or t["signal"] >= t["entry"]:
        raise ValueError("行情或下单时序错误")
    signal = t["signal"] if "group_date" not in t else t.get("confirmed") or t["signal"]
    if quotes.days[signal] + 1 != e:
        raise ValueError("确认后首个开盘与入场日不一致")
    buy = number(t["entry_raw"])
    sell = number(t["exit_raw"])
    close(buy, quotes.open[e, j], "联动入场开盘", 1e-8)
    close(t["entry_factor"], quotes.factor[e, j], "联动入场因子", 1e-8)
    info = f"信号 {t['signal']}"
    if confirm:
        info += f" · 群组确认 {confirm} · 编号 {t['wave']}"
    if t.get("roles"):
        info += " · " + t["roles"]
    elif t.get("identity"):
        roles = [
            k
            for i, k in enumerate(("龙头", "中军", "弹性", "小弟"))
            if int(t["identity"]) & (1 << i)
        ]
        if roles:
            info += " · " + "、".join(roles)
    description = CAUSES.get(t["reason"], t["reason"] or "期末盯市")
    if "group" in t and "wave" not in t:
        if t["reason"]:
            description = {
                1: "P01 普通卖点",
                2: "最高收盘回撤 5%",
                3: "到期退出",
                4: "弹性或小弟走弱",
                7: "资格失效",
            }[int(float(t["reason"]))]
        info += f" · 下单时占用 {float(t['spent']):.4f} 净值单位"
    net = mark = None
    time = ""
    if t["exit"]:
        d = quotes.days[t["exit"]]
        if not t["entry"] <= t["exit_signal"] < t["exit"]:
            raise ValueError("卖点日期不符")
        info += " · 卖出信号 " + t["exit_signal"]
        if t["reason"] == "writeoff" or t["status"] in ("退市归零", "归零"):
            net = -100.0
            description = "退市按零值核销"
        else:
            close(sell, quotes.open[d, j], "联动卖出开盘", 1e-8)
            close(t["exit_factor"], quotes.factor[d, j], "联动卖出因子", 1e-8)
            ratio = quotes.factor[d, j] / quotes.factor[e, j]
            net = 100 * (sell * ratio / buy * (1 - rate) - 1)
            info += f" · 卖买因子比 {ratio:.7f}"
            time = "09:30"
        close(net, 100 * float(t["net"]), "联动单笔净收益", 1e-7)
    else:
        mark = 100 * (float(t["value"]) / float(t["spent"]) - 1)
    flags = t.get("exit_flags", "").split("|")
    if t.get("action") == "4":
        for flag, label in [
            ("flex_weak", "弹性弱"),
            ("followers_weak", "小弟弱"),
            ("lost_seal", "龙头断板"),
            ("failed_touch", "触板未封"),
        ]:
            if flag in flags:
                info += " · " + label
    reason = description.replace("跟随转弱", "跟随走弱")
    return trade(
        t["code"],
        t["entry"],
        t["exit"],
        net,
        t.get("sector") or t.get("label", ""),
        t["signal"],
        reason,
        buy,
        sell,
        info,
        mark,
        "09:30",
        time,
    )


def register(
    book,
    quotes,
    folder,
    metrics,
    label,
    family,
    status,
    rules,
    note,
    files,
    stage="full",
    core=False,
):
    sample, suffix = STAGES[stage]
    key = metrics["case"]
    root = folder + "/" + key + suffix
    ref = read_csv(root + "/orders.csv")
    data = read_csv(root + "/nav.csv")
    close(metrics["cost"], 0.36908, "同费比较")
    trades = [transaction(v, quotes, 0.0036908) for v in ref if v["entry"]]
    inventory = []
    active = 0
    for day in data:
        cash = float(day["cash"])
        mark = float(day["nav"]) - cash
        if not math.isfinite(mark) or mark < -1e-9:
            raise ValueError("现金和账户净值不符")
        active += float(day["buys"]) - float(day["sells"])
        close(active, day["positions"], "持仓日历")
        inventory.append(
            [
                cash,
                mark,
                *[
                    float(day[k])
                    for k in (
                        "positions",
                        "bids",
                        "pending",
                        "buys",
                        "sells",
                        "missed",
                        "delayed",
                    )
                ],
            ]
        )
    if stage != "full":
        note += " 窗口首日空仓，和直接截取连续净值不同。"
    slug = "lab-" + key + "-" + stage
    return book.profile(
        slug,
        "core" if core else "p01",
        label + " · " + sample,
        family=family,
        status=status,
        cost=FEE,
        rules=rules,
        note=note,
        files=[
            root + "/nav.csv",
            root + "/orders.csv",
            *files,
            *NOTES,
            quotes.panel,
            quotes.source,
        ],
        rows=trades,
        dates=[v["day"] for v in data],
        nav=[v["nav"] for v in data],
        expected={
            "n": metrics["closed"],
            "win": metrics["win"],
            "dd": metrics["dd"],
            "total": metrics["total"],
            "open": metrics["open_end"],
        },
        inventory=inventory,
        price=PRICE_NOTE,
        exposure=float(metrics["exposure"]),
        roleLab=True,
        roleWindow=stage,
        related="role-comparison",
        blocks=[int(float(metrics[k])) for k in ("missed", "delayed")],
    )


def lookup(path):
    return {(r["case"], r["slice"]): r for r in read_csv(path)}


def independent(book, quotes):
    records = lookup(INDEP + "/metrics.csv")
    ref = LAB + "/frozen.json"
    history = LAB + "/history/nominees.json"
    alternate = LAB + "/coverage/frozen.json"
    alt = next(v for v in load_json(alternate)["versions"] if v["year"] == 2025)
    descriptions = load_json(history)["nominees"]
    for exp, label, path, rules in [
        ("locked", "第 6 项冻结", ref, load_json(ref)["terms"]),
        ("base", "十日行情回稳", history, descriptions["base"]["terms"]),
        ("safety", "混合行情回稳", history, descriptions["safety"]["terms"]),
        ("coverage", "提高覆盖率", alternate, alt["terms"]),
    ]:
        note = (
            "2026 复核未通过。回测含停牌、跌停顺延及退市按零核销。"
            if exp == "locked"
            else "事后探索，结果会随建库参数及开盘时点改变。"
        )
        if exp == "safety":
            rules = {
                **rules,
                "风险过滤": "排除低于 3 元、近五日至少两次跌停或当日一字跌停",
            }
        for source, desc in NAMES.items():
            for stage in STAGES:
                yield register(
                    book,
                    quotes,
                    INDEP,
                    records[exp + "-" + source, stage],
                    label + " · " + desc,
                    "日线角色 · 同费复核",
                    "未通过" if exp == "locked" else "事后筛选",
                    {"库": desc, **rules},
                    note,
                    [INDEP + "/metrics.csv", path],
                    stage,
                    core=True,
                )


def linked(book, quotes):
    mix = lookup(MIX + "/accounts.csv")
    detail = lookup(FINE + "/accounts.csv")

    def emit(
        folder,
        data,
        key,
        label,
        group,
        rules,
        note,
        files,
        stages=("full",),
        status="事后筛选",
    ):
        for stage in stages:
            yield register(
                book,
                quotes,
                folder,
                data[key, stage],
                label,
                group,
                status,
                rules,
                note,
                [
                    (MIX if folder == MIX + "/accounts" else folder) + "/accounts.csv",
                    *files,
                ],
                stage,
            )

    yield from emit(
        MIX + "/accounts",
        mix,
        "standard-peer-0-0-0",
        "P01 标准",
        "P01 买卖联动",
        {"开仓": "标准 P01，20:00 截止，前一晚有仓不拟新单。", "卖出": "原卖点"},
        "空仓起步，不带入原窗口的持仓和订单。行业为按历史日期补采。",
        [MIX + "/audit.json"],
        ("reset-review", "reset-short"),
        status="基准对照",
    )
    for low, sell in [
        (550, 19),
        (550, 0),
        (550, 8),
        (550, 39),
        (600, 19),
        (600, 0),
        (600, 39),
        (500, 19),
        (650, 19),
    ]:
        for source, desc in NAMES.items():
            if source == "theme" and sell in (0, 39):
                continue
            texts = {
                19: "跟随弱退出",
                0: "只改买点",
                8: "原卖点加跟随弱",
                39: "仅回撤和到期",
            }
            title = f"{low / 100:g}% 突破 · {texts[sell]}"
            if sell in (8, 19):
                title += " · " + desc
            criteria = {
                "开仓": f"原 P01 排序，{low / 100:g}% < 信号日涨幅 ≤ 9.5%，次日开盘涨幅 < 3%",
                "试验变更": SELLS[sell],
                "退出": (
                    "同轮弹性或小弟，任一组有报价至少 2 只、下跌至少 60%、均值跌至少 1%。"
                    if sell in (8, 19)
                    else ""
                )
                + ("保留原普通卖点。" if sell in (0, 8) else "停用原普通卖点。")
                + "保留最高收盘回撤 5% 和第 4 日检查，均受原情绪规则约束。",
            }
            if sell in (8, 19):
                criteria["同行"] = desc + "，信号前 1～120 日，锁定一轮，剔除本股。"
            yield from emit(
                FINE,
                detail,
                f"lower-{source}-{low}-{sell}",
                title,
                "P01 买卖联动",
                criteria,
                "看过全期后的探索。最近 47 日交易很少。主题代理仍有目录事后可得性风险。线上未采用。",
                [FINE + "/same_entry.csv", FINE + "/direct.json", FINE + "/random.csv"],
                STAGES
                if (sell == 19 and low in (550, 600))
                or (low == 550 and source == "peer")
                else ("full",),
            )
    for source, desc in NAMES.items():
        specs = [
            (1, 0, 0),
            (2, 0, 0),
            (9, 0, 0),
            (0, 7, 0),
            (9, 8, 19),
            (0, 0, 19),
            *((0, 0, k) for k in (1, 2, 3, 6, 7, 8, 10, 16)),
        ]
        for p, b, s in specs:
            key = f"standard-{source}-{p}-{b}-{s}"
            pool, buy, sell = labels.POOLS[p], labels.BUYS[b], labels.SELLS[s]
            early = (p, b, s) == (9, 8, 19)
            strict = (p, b, s, source) == (1, 0, 0, "peer")
            name = "前段选定的联动" if early else (pool if p else buy if b else sell)
            note = "沿用标准 P01 的行业与概念选择时点。按同一历史角色群观察，次日开盘尝试交易。"
            if strict:
                note += "第 7 项主检验未通过。"
            if early:
                note += "使用截至 2025 年的分段成绩选定。价格联动库在 2026 年重启亏损。"
            yield from emit(
                MIX + "/accounts",
                mix,
                key,
                name + " · " + desc,
                "P01 分项与前段联动",
                {
                    "开仓": buy,
                    "试验变更": pool,
                    "退出": sell,
                    "同行": desc + "，信号前 1～120 日，剔除本股。",
                },
                note,
                [MIX + "/same_entry.csv", MIX + "/selection.json"],
                ("full",),
                status="未通过" if strict else "补充探索",
            )


def allocations(book, quotes):
    """只显示有完整逐日账本的窗口。各档都保留同仓位的 P01 和只改买点对照。"""
    folder = MIX + "/allocation"
    metrics = lookup(folder + "/slices.csv")
    for slots, size in ((1, 60), (2, 100), (3, 100), (5, 100)):
        for strategy, desc in (
            ("p01", "原 P01 条件"),
            ("entry", "只改买点"),
            ("linked", "5.5% 跟随弱退出"),
            ("strict", "6% 跟随弱退出"),
        ):
            linked_exit = strategy in ("linked", "strict")
            opening = {
                "p01": "沿用 P01",
                "entry": "5.5% < 信号日涨幅 ≤ 9.5%，开盘涨幅 < 3%",
                "linked": "5.5% < 信号日涨幅 ≤ 9.5%，开盘涨幅 < 3%",
                "strict": "6% < 信号日涨幅 ≤ 9.5%，开盘涨幅 < 3%",
            }[strategy]
            key = f"{strategy}-peer-{slots}-{size}-flat-0-0"
            stages = (
                STAGES
                if slots == 3 and strategy in ("linked", "entry", "p01")
                else ("full",)
            )
            for stage in stages:
                yield register(
                    book,
                    quotes,
                    folder,
                    metrics[key, stage],
                    f"{slots} 仓 · {size}% · {desc}",
                    "P01 仓位对照",
                    "事后筛选",
                    {
                        "候选": "P01 顺序，每日按可用空位取不同股票。受阻不递补。",
                        "买点": opening,
                        "每笔额度": f"现金除以空位、净值 × {size}% ÷ {slots}，取小值。",
                        "卖出": (
                            "价格联动库前 1～120 日，锁定一轮，剔除本股。弹性或小弟至少 2 只有效、"
                            "至少 60% 下跌且均值跌至少 1%，取代普通卖点。保留回撤与到期规则。"
                            if linked_exit
                            else "沿用原 P01 卖点"
                        ),
                    },
                    "收盘已有头寸占用名额，次日卖出款不提前分配。百分比为新单额度计算系数，持有中不再平衡。线上未采用。",
                    [folder + "/slices.csv", folder + "/comparison.csv"],
                    stage,
                )


def comparison(book, cases):
    profiles = [
        next(p for p in book.profiles if p["id"] == "p01-" + name)
        for name in ("standard", "rotation")
    ]
    profiles.extend(p for p in cases if p["id"].endswith("-full"))
    book.table(
        "role-comparison",
        "p01",
        "概念角色与 P01 · 同期同费",
        ["方案", "状态", "已结", "净胜率%", "累计%", "回撤%", "笔均%", "说明"],
        [
            [
                p["title"],
                p["status"],
                *[p["metrics"][k] for k in ("n", "win", "total", "dd", "mean")],
                p["note"],
            ]
            for p in profiles
        ],
        "2022-01-04 至 2026-12-04。均含 0.36908% 往返成本。除同开盘换仓对照外，待卖不预支。点击查看每笔。",
        NOTES,
        ids=[p["id"] for p in profiles],
        sources=[p["files"][0] for p in profiles],
    )
    path = MIX + "/same_entry.csv"
    second = FINE + "/same_entry.csv"
    rows = [
        (sample, r)
        for data, buy, sample in [
            (path, "0", "原始 P01"),
            (second, "25", "5.5% 限涨限开"),
        ]
        for r in read_csv(data)
        if r["buy"] == buy and r["original"] == "0"
    ]
    book.table(
        "role-sells",
        "p01",
        "固定 P01 的 114 笔或改买点的 97 笔 · 换卖点对照",
        [
            "买入批次",
            "库",
            "条件",
            "配对数",
            "改变",
            "提前",
            "延后",
            "更优",
            "更差",
            "变动均差pp",
            "变动中位pp",
            "全部均差pp",
        ],
        [
            [
                sample,
                NAMES[r["source"]],
                labels.SELLS[int(r["sell"])],
                *[
                    number(r[c])
                    for c in (
                        "n",
                        "changed",
                        "earlier",
                        "later",
                        "better",
                        "worse",
                        "on_change",
                        "median",
                        "all_mean",
                    )
                ],
            ]
            for sample, r in rows
        ],
        "正数代表换卖点后收益提高。虚拟持仓可能重叠，只用于单笔配对分析，不能连乘为账户收益。pp 为百分点。",
        [path, second, NOTES[0]],
    )
    path = MIX + "/all_standard.csv"
    records = read_csv(path)
    book.table(
        "role-grid",
        "p01",
        "P01 · 候选、买点、卖点交叉",
        [
            "候选",
            "买点",
            "卖点",
            "两库最少平仓",
            "较低净胜率%",
            "较低累计%",
            "较大回撤%",
            "去最佳三笔较低%",
            "十种口径盈利数",
            "十种口径胜对照数",
        ],
        [
            [
                labels.POOLS[int(r["pool"])],
                labels.BUYS[int(r["buy"])],
                labels.SELLS[int(r["sell"])],
                *[
                    number(r[k])
                    for k in (
                        "both_full_closed",
                        "both_full_win",
                        "both_full_total",
                        "both_full_dd",
                        "both_full_drop3",
                        "n_positive",
                        "n_better",
                    )
                ],
            ]
            for r in records
        ],
        "原 P01 门下 20,832 组。胜率、累计、回撤分别取两个库各列较差端，不能视为同一个账户。十种口径为两库乘五个窗口。结果含事后选参。",
        [path, NOTES[0]],
    )


def add(book):
    if not (ROOT / LAB).is_dir():
        return
    from . import role_checks
    from .role_diagnostics import (
        substitute,
        minute_events,
        execution_table,
        focused_tables,
        opportunity_tables,
        extra_accounts,
        extra_tables,
    )

    if not (ROOT / FINE / "direct.json").is_file():
        raise ValueError("角色复核未完成，请按联动研究说明核对 direct.json")
    quotes = Quotes(CORE)
    profiles = [
        *linked(book, quotes),
        *independent(book, quotes),
        *allocations(book, quotes),
        *substitute(book, quotes),
        *role_checks.original(book, quotes),
        *extra_accounts(book, quotes),
    ]
    comparison(book, profiles)
    execution_table(book)
    minute_events(book)
    focused_tables(book)
    opportunity_tables(book)
    extra_tables(book)
    role_checks.add(book)
