"""将本目录的冻结表转为供选择使用的年表和压力比较。命令行校验只比对，不覆盖。"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from .. import inputs
from ..inputs import DIRECT, FIRST
from . import archive as a
from . import grid
from . import library as lib

ROOT = Path(__file__).resolve().parent
STAGES = (
    "search",
    "details",
    "verification",
    "context",
    "regimes",
    "intraday",
    "stress",
    "resilience",
    "trials",
    "stability",
    "dependence",
    "review",
    "failures",
)
LABELS = dict(
    v4="线上 v4",
    K15W="K15W",
    KK4="双 K 四日",
    J="慢侧分批",
    L35="L35",
    L45_U="L45_U",
    GH40="GH40",
    GH45="GH45",
    M40="M40",
    P45="P45",
    D6_45="D6_45",
    D7_45="D7_45",
    Past="上轮 Past",
    F="F 综合分",
    FS="FS 同 GH40",
    FI="FI 独立",
    FC="FC 共用",
    FIC="FIC 共用独立",
    F85="F85 八五折",
    FA="FA 近期分",
    FB="FB 历史固定",
    FR="FR 分期",
    MaxA="MaxA 近期高点",
    MaxR="MaxR 同 GH45",
)
CORE = (
    *inputs.OLD,
    "GH40",
    "GH45",
    "F",
    "FI",
    "FC",
    "FIC",
    "F85",
    "D7_45",
    "MaxA",
    "FB",
    "FR",
)
FAMILY = ("v4", "L45_U", "GH40", "GH45", "F", "FI", "FC", "F85", "D7_45", "FR")
EXTENDED = (
    "GH40",
    "GH45",
    "F",
    "FI",
    "FC",
    "FIC",
    "F85",
    "D6_45",
    "D7_45",
    "MaxA",
    "FB",
    "FR",
)
LIMIT = "[历史证据及限制](../../../docs/A21337_VALIDATION.md)"
HEAD = f"[选择摘要](README.md) · [参数](RULES.md) · [年度](ANNUAL.md) · [压力](EVIDENCE.md) · [复算](REPLAY.md) · {LIMIT}"
RANGES = {FIRST: "2023-04-10 起", DIRECT: "2025-01-16 起"}


@lru_cache(maxsize=None)
def get(stage, name):
    return a.read(stage, name)


def detail(name):
    return get("details", name)


def pct(value, d=False):
    return (f"{value:+.2%}" if d else f"{value:.2%}").replace("-0.00%", "0.00%")


def plus(v):
    return pct(v, True)


def sig(x):
    return f"{x:+.3f}"


def line(r):
    return f"{r.w:.0f}/{r.n:.0f} · {pct(r.win)} · {plus(r.gain)} · {pct(r.dd)}"


def table(fields, rows):
    values = [fields, ["---"] + ["---:"] * (len(fields) - 1), *rows]
    assert all(len(v) == len(fields) for v in values)
    return "\n".join("| " + " | ".join(map(str, v)) + " |" for v in values)


def year_panel(d, start, keys):
    leave = d[d.start == start].set_index(["tag", "year"], verify_integrity=True)
    years = [2023, 2024, 2025, 2026] if start == FIRST else [2025, 2026]
    headings = [
        str(year) + ("¹" if year == years[0] else "²" if year == 2026 else "")
        for year in years
    ]
    return table(
        ["方案", *headings, "全段"],
        [
            [LABELS[k]] + [line(leave.loc[k, year]) for year in [*years, 0]]
            for k in keys
        ],
    )


def annual():
    t = detail("annual")
    m = detail("price_annual")
    newer = m[m.bound == "all"]
    cases = [
        "# 分年度交易结果",
        HEAD,
        f"截至 **2026-12-04**。各格顺序为 **胜笔/平仓 · 胜率 · 当期累计收益 · 最大收盘回撤**。同一次信号的快慢两侧、分批卖出合成一笔，最后一份卖出时结算胜负。年度跨年延续持股、待卖、两侧现金和已平仓历史。年度收益从上年末收盘净值起算，年度回撤峰值从上年末重设。全段按原始净值路径计算。¹ 首年从标题所列日期空仓启动。² 末年只到 12 月 4 日。两次启动覆盖相同的近期行情，不能相加。{LIMIT}适用于全表。历史复用了多次，不含成本、容量、本金及整手，不能证明实际成交或未来收益。",
        "## 主估价，注册制以来",
        "2023-04-10 启动。只有直接竞价证据且价量匹配才按开盘改善。否则用限价与当日高低的保守交界。该价格可能不在首根穿价分钟内。成交可能性只在下单后判断。下半页按首根分钟重新计价。",
        year_panel(t, FIRST, lib.ALL),
        "## 主估价，直接竞价资料以来",
        "2025-01-16 重新空仓。起始日表示直接竞价资料可用的时间，不表示之后每一张订单都有竞价证明。",
        year_panel(t, DIRECT, lib.ALL),
    ]
    for b in lib.CUTS:
        x = t[(t.start == b) & (t.year > 0)].set_index(["tag", "year"])
        years = sorted(set(y for k, y in x.index))
        cases.extend(
            [
                "## " + RANGES[b] + "逐年末累计收益",
                "同一个起点一直持有至每年最后一个覆盖日，与上面的单年收益区别列出。",
                table(
                    ["方案", *[str(y) for y in years]],
                    [
                        [LABELS[k]] + [plus(x.loc[k, y].cumulative) for y in years]
                        for k in CORE
                    ],
                ),
            ]
        )
    carry = detail("carry").set_index(["tag", "cut"])
    cold = detail("history").set_index(["tag", "section"])
    recent = t[(t.start == DIRECT) & (t.year == 0)].set_index("tag")
    cases.extend(
        [
            "## 接续和重新启动",
            "接续列从 2023-04-10 开始运行，再以指定切点的前一收盘净值为基准统计。重启列只重置账户，历史市场特征及此前首名活跃度仍按截至当时的信息计算。2026 从该年首个交易日起。",
            table(
                ["方案", "直接竞价期接续", "直接竞价期重启", "2026 接续", "2026 重启"],
                [
                    [
                        LABELS[k],
                        line(carry.loc[k, DIRECT]),
                        line(recent.loc[k]),
                        line(carry.loc[k, 20260101]),
                        line(cold.loc[k, "year26"]),
                    ]
                    for k in CORE
                ],
            ),
            "## 更早历史和两个互不重叠的区间",
            "早段 2011–2016 缺少直接竞价，估算不按开盘改善，早期资料质量与近期不同。2017–2023-04-07 参与本轮评分。2023-04-10 至 2025-01-15 与近期两段分别启动，先后不重叠。早段结果用于揭示失效风险。",
            table(
                [
                    "方案",
                    "2011–2016",
                    "2017 至注册制前",
                    "注册制至直接竞价前",
                    "直接竞价期",
                ],
                [
                    [
                        LABELS[k],
                        line(cold.loc[k, "early"]),
                        line(cold.loc[k, "past"]),
                        line(cold.loc[k, "pre"]),
                        line(recent.loc[k]),
                    ]
                    for k in CORE
                ],
            ),
        ]
    )
    for b in lib.CUTS:
        cases.extend(
            [
                "## 首根穿价分钟，" + RANGES[b],
                "没用竞价改善时，找首根严格越价的分钟。买入用报价和该分钟最高价中的较低者，卖出取报价和该分钟最低价中的较高者，按整套账户重放。缺分钟则拒绝该次成交。此法约束价格区间，不能确认排队、成交量和时间顺序。",
                year_panel(newer, b, lib.ALL),
            ]
        )
    cases.append(
        "参见[主表 CSV](details/annual.csv)、[分钟计价年度](details/price_annual.csv)、[其他起点](details/history.csv)及[完整账户说明](REPLAY.md)。year 等于 0 是汇总行，计算逐年复利时必须排除。"
    )
    return "\n\n".join(cases) + "\n"


def read_at(phase, name, b, *extra):
    d = get(phase, name)
    return d[d.start == b].set_index(["tag", *extra], verify_integrity=True)


def core():
    text = [
        "# 单位风险、实际成交与过拟合检查",
        HEAD,
        "截至 2026-12-04。各表比较同一起点的独立空仓账户。压力路径逐笔重新模拟。抽样只对已发生的固定路径重排，不能替代交易重放。所有比率受历史选择和资料覆盖限制。",
    ]
    for b in lib.CUTS:
        p = read_at("details", "summary", b)
        r = read_at("details", "risk", b, "risk")
        proof = read_at("details", "proof", b)
        cover = read_at("context", "coverage", b)
        stats = read_at("stability", "intervals", b)
        text.extend(
            [
                "## " + RANGES[b] + "的风险和证据",
                "夏普按 242 日年化并假设无风险收益为零。等波动列用整段波动率把日收益换到 15% 年化，只能事后分析。另列在收盘空仓时用此前 242 日风险估算、只允许留现金的 15% 目标方案。该方案不改变原持仓。胜率区间按二项精确区间算，交易不独立时只能参考。",
                table(
                    [
                        "方案",
                        "累计收益",
                        "收盘回撤",
                        "年化波动",
                        "夏普",
                        "平均仓位",
                        "等波动收益",
                        "滚动留现收益",
                        "滚动留现回撤",
                        "胜率 95% 区间",
                    ],
                    [
                        [
                            LABELS[k],
                            plus(p.loc[k].gain),
                            pct(p.loc[k].dd),
                            pct(p.loc[k].vol),
                            f"{p.loc[k].sharpe:.2f}",
                            pct(p.loc[k].mean_gross),
                            plus(r.loc[k, "same15"].gain),
                            plus(r.loc[k, "15_242"].gain),
                            pct(r.loc[k, "15_242"].dd),
                            f"{stats.loc[k].lo:.1%}–{stats.loc[k].hi:.1%}",
                        ]
                        for k in CORE
                    ],
                ),
                "买入、卖出及两端均按同一笔信号合并全部成交单。两端要求全部买卖成交单均由直接竞价支持。薄弱指这笔至少有一张盘中成交单只有 1 至 4 根严格越价分钟。偏离指主估价不在第一根穿价分钟的区间内，按委托计。分钟回撤、分钟内不利排序和收盘回撤不能相互替代。",
                table(
                    [
                        "方案",
                        "交易数",
                        "买入",
                        "卖出",
                        "两端",
                        "薄弱",
                        "偏离单",
                        "卖单未成次数",
                        "分钟回撤",
                        "不利排序回撤",
                        "不利峰谷日",
                    ],
                    [
                        [
                            LABELS[k],
                            cover.loc[k].n,
                            cover.loc[k].buys,
                            cover.loc[k].sells,
                            cover.loc[k].both,
                            cover.loc[k].thin,
                            proof.loc[k].incompatible,
                            proof.loc[k].denied_sales,
                            pct(proof.loc[k].minute),
                            pct(proof.loc[k].adverse),
                            proof.loc[k].worst_day,
                        ]
                        for k in CORE
                    ],
                ),
            ]
        )
        stress = read_at("stress", "scenes", b, "scenario")
        minutes = read_at("intraday", "summary", b, "mode")
        text.extend(
            [
                "### 改变成交条件后的收益与回撤",
                "各格为累计收益 / 最大收盘回撤。首根、第五根和第十根指在无开盘改善时，按相应穿价分钟内的不利价计，穿价次数不足时不成交。迟报指盘中只取 09:35 之后至 14:56 的第五根。错过开盘则所有订单都依靠分钟。延卖统一迟一个交易日发首张卖单。半量按日线主估价，买单成交半量，卖单首个可成交日成交余量的一半，未清部分继续排队。",
                table(
                    [
                        "方案",
                        "首根",
                        "第五根",
                        "第十根",
                        "迟报",
                        "错过开盘第五根",
                        "首根延卖",
                        "买卖半量",
                    ],
                    [
                        [LABELS[k]]
                        + [
                            f"{plus(t.gain)} / {pct(t.dd)}"
                            for t in [
                                *(
                                    minutes.loc[k, m]
                                    for m in (
                                        "minute",
                                        "fifth",
                                        "tenth",
                                        "delay",
                                        "miss_open5",
                                        "minute_late",
                                    )
                                ),
                                stress.loc[k, "both50"],
                            ]
                        ]
                        for k in CORE
                    ],
                ),
            ]
        )
        if b == DIRECT:
            text.extend(
                [
                    "### 限制哪些成交可用",
                    "只认开盘是撮合压力，日内不能改用其他订单。买卖都限制时若卖不出继续持有。撤去开盘五根的估价与主表的纯日线极端压力有别。累计收益不代表真实排队保证。",
                    table(
                        [
                            "方案",
                            "主估价",
                            "只开盘买",
                            "只开盘卖",
                            "买卖只开盘",
                            "全撤开盘且按日界要求五根",
                            "再延卖一日",
                        ],
                        [
                            [
                                LABELS[k],
                                plus(p.loc[k].gain),
                                plus(minutes.loc[k, "open_buy"].gain),
                                plus(minutes.loc[k, "open_sell"].gain),
                                plus(stress.loc[k, "strictOpen"].gain),
                                plus(stress.loc[k, "hard"].gain),
                                plus(stress.loc[k, "hard_late"].gain),
                            ]
                            for k in CORE
                        ],
                    ),
                ]
            )
        dep = read_at("dependence", "components", b, "component")
        omit = read_at("dependence", "missing", b, "degree")
        d = get("dependence", "groups")
        d = d[d.start == b]
        symbol = d[d.type == "symbol"].groupby("tag").gain.min()
        cyc = d[
            (d.tag == d.source) & (d.type.isin(["cycles1", "cycles2", "top3"]))
        ].set_index(["tag", "type"])
        effect = get("dependence", "several")
        renew = effect[
            (effect.start == b) & (effect.component == "renew") & (effect.n_top == 2)
        ].set_index("tag")
        text.extend(
            [
                "### 单一股票及持仓轮次的影响",
                "漏单枚举所有可对应下一交易日的首名，不只用原先成交的股票。拒绝一次或多次后重走余下全部账户。删股票取消指定证券的全部买入，取最差结果。相交的持有期合成一轮，删轮次时取消整个区间的新买。前三笔占比按正的对数贡献除以总对数收益计算。",
                table(
                    [
                        "方案",
                        "前三笔占比",
                        "漏一次最低",
                        "漏两次最低",
                        "漏三次最低",
                        "删一股最低",
                        "取消最好轮次",
                        "取消最好两轮",
                        "取消前三笔",
                    ],
                    [
                        [
                            LABELS[k],
                            pct(p.loc[k].top3),
                            *[plus(omit.loc[k, j].low) for j in (1, 2, 3)],
                            plus(symbol[k]),
                            *[
                                plus(cyc.loc[k, j].gain)
                                for j in ("cycles1", "cycles2", "top3")
                            ],
                        ]
                        for k in CORE
                    ],
                ),
                "### 单独去掉一项规则后的收益",
                "从原始计划改一项并重放，不代表各项差异能相加。取消首份提前卖出只到慢侧到期日，次份转弱规则保留。取消两次续持先找单次最有利的两个信号，再同时关闭并重走全部交易。分配改为等分时其余预算不动。",
                table(
                    [
                        "方案",
                        "原收益",
                        "等分",
                        "全关续持",
                        "取消两次续持",
                        "不分批",
                        "取消首份提前卖",
                        "不提卖价",
                        "v4 买价",
                        "取消利润保护",
                    ],
                    [
                        [
                            LABELS[k],
                            plus(p.loc[k].gain),
                            plus(dep.loc[k, "even"].gain),
                            plus(dep.loc[k, "renew"].gain),
                            plus(renew.loc[k].result) if k in renew.index else "—",
                            *[
                                plus(dep.loc[k, j].gain)
                                for j in (
                                    "split",
                                    "independent",
                                    "no_lift",
                                    "original_bid",
                                    "no_defense",
                                )
                            ],
                        ]
                        for k in EXTENDED
                    ],
                ),
            ]
        )
        risk = read_at("review", "summary", b, "mode", "timing")
        z = read_at("resilience", "comparison", b, "scene", "ref")
        text.extend(
            [
                "### 晨核和交易失败",
                "公告标题里有审查、立案、解禁等词汇仅构成模拟不确定性。没有把标题直接判为禁买。已知禁买不放行。收盘否决还会修改首名活跃度和持仓退出可见信息，早晨否决只取消当天新增。共同与单方列各用 8,192 条随机日历，数值表示累计收益超过 L45_U 的路径比例。共同指双方使用相同故障，单方指对手正常。连续中断平均三天，长期故障占比设为 10%。复合情景独立注入 10% 漏买、5% 延卖、买卖各 20% 首次半量和 10% 撤开盘且要求五根穿价。",
                table(
                    [
                        "方案",
                        "收盘否决最差",
                        "晨核否决最差",
                        "共同漏买 10%",
                        "单方漏买 10%",
                        "共同中断",
                        "共同复合故障",
                        "单方复合故障",
                    ],
                    [
                        [
                            LABELS[k],
                            plus(risk.loc[k, "matched", "close"].worst),
                            plus(risk.loc[k, "matched", "morning"].worst),
                            pct(z.loc[k, "miss10", "L45_U"].g_more),
                            pct(z.loc[k, "miss10", "L45_U"].vs_clean),
                            pct(z.loc[k, "streak", "L45_U"].g_more),
                            pct(z.loc[k, "scattered", "L45_U"].g_more),
                            pct(z.loc[k, "scattered", "L45_U"].vs_clean),
                        ]
                        for k in FAMILY
                        if k != "L45_U"
                    ],
                ),
            ]
        )
        run = read_at("stability", "rolling", b, "days", "style", "ref")
        change = read_at("stability", "relative", b, "mask", "mood", "ref")
        text.extend(
            [
                "### 改变开始日期和参数",
                "各格为累计收益超过相同条件对手的比例。逐日移动起点并从空仓重新启动，126 日或 242 日模拟净值。重叠窗口不是独立观察。报价、期限、共同误差比较采用两边相同的 4,096 组参数扰动。共同误差还涉及强度和市场门。不会拿扰动结果重新寻优。",
                table(
                    [
                        "方案",
                        "126 日对 v4",
                        "242 日对 v4",
                        "126 日对 L45_U",
                        "242 日对 L45_U",
                        "报价对 L45_U",
                        "期限对 L45_U",
                        "共同对 L45_U",
                    ],
                    [
                        [
                            LABELS[k],
                            *[
                                pct(run.loc[k, w, "reset", j].above)
                                for j in ("v4", "L45_U")
                                for w in (126, 242)
                            ],
                            *[
                                pct(change.loc[k, m, 0, "L45_U"].gain)
                                for m in ("quotes", "times", "joint")
                            ],
                        ]
                        for k in EXTENDED
                        if k != "FR"
                    ],
                ),
            ]
        )
        contrast = read_at("trials", "signs", b, "ref")
        boot = read_at("stability", "bootstrap", b, "ref", "block", "metric")
        text.extend(
            [
                "### 比较固定规则和从全部组合挑选的结果",
                "两组对手均取同日日历。差为本方案累计对数增长减对手。区间按 20 日移动循环块同步重抽 8,192 次，取 2.5% 和 97.5% 分位。末列将固定路径分为连续 12 段，同时翻转所有策略相对对手的分段差，穷举 4,096 种符号。p 为达到原差值的比例。全网格列每次对整张网格及当前候选取最大值。该压力依赖块对称和可交换假设，未覆盖之前全部探索，也未经独立样本验证。",
            ]
        )
        for j in ("v4", "L45_U"):
            rows = []
            for k in EXTENDED:
                v = contrast.loc[k, j]
                x = boot.loc[k, j, 20, "log"]
                rows.append(
                    [
                        LABELS[k],
                        sig(v.delta),
                        f"{sig(x.low)} 至 {sig(x.high)}",
                        int(v.positive),
                        int(v.negative),
                        sig(v.omit_two),
                        f"{v.p_pair:.4f}",
                        f"{v.p_max:.4f}",
                    ]
                )
            text.extend(
                [
                    "#### 相对 " + LABELS[j],
                    table(
                        [
                            "方案",
                            "差",
                            "95% 区间",
                            "领先段",
                            "落后段",
                            "去最佳两段后",
                            "单个 p",
                            "全网格 p",
                        ],
                        rows,
                    ),
                ]
            )
        main = read_at("regimes", "allocation", b, "mode", "scope", "component")
        minute = read_at("intraday", "allocation", b, "mode", "component")
        text.extend(
            [
                "### 收益来源",
                "从两本完全相同的 v4 账出发，对所有开关组合重新记账，再对所有加入顺序的边际增量取平均。资格和倍率合为一组，组内先换资格再换倍率。各项和等于该口径下相对 v4 的累计对数收益差，不能解读成某一天的百分比。",
                table(
                    [
                        "开关",
                        "GH40 日界",
                        "GH45 日界",
                        "GH40 首分钟",
                        "GH45 首分钟",
                        "GH45 第五根",
                        "GH45 首分钟延卖",
                    ],
                    [
                        [
                            label,
                            sig(main.loc["GH40", "matched", "all", k].log),
                            sig(main.loc["GH45", "matched", "all", k].log),
                            sig(minute.loc["GH40", "minute", k].log),
                            *[
                                sig(minute.loc["GH45", m, k].log)
                                for m in ("minute", "fifth", "minute_late")
                            ],
                        ]
                        for k, label in zip(
                            (
                                "eligibility",
                                "multiplier",
                                "bid",
                                "ask",
                                "clock",
                                "trail",
                                "renew",
                                "protect",
                                "split",
                                "fund",
                            ),
                            (
                                "K 资格",
                                "基础预算倍率",
                                "买入折让",
                                "卖价",
                                "基准期",
                                "突破回撤",
                                "续持",
                                "利润保护",
                                "慢侧分批",
                                "资金调拨",
                            ),
                            strict=True,
                        )
                    ],
                ),
            ]
        )
    text.append(
        "参见[成交证据](details/proof.csv)、[风险](details/risk.csv)、[归因](context/coverage.csv)、[报价压力](intraday/summary.csv)、[重选和折半](trials/half.csv)、[复查说明](REPLAY.md)及"
        + LIMIT
        + "。"
    )
    return "\n\n".join(text) + "\n"


def candidates():
    """近期按信号归并。交易自身回报和账户对数贡献单列，方便查找薄弱成交。"""
    import pandas as pd

    entries = get("context", "entries")
    tickets = detail("orders")
    fields = []
    for k in CORE:
        one = entries[(entries.start == DIRECT) & (entries.tag == k)].sort_values(
            "buy", ascending=False
        )
        for t in one.itertuples():
            o = tickets[
                (tickets.tag == k)
                & (tickets.start == DIRECT)
                & (tickets.signal == t.signal)
            ]
            buy = o[(o.action == "buy") & (o.px > 0)]
            sell = o[(o.action == "sell") & (o.px > 0)]

            def desc(q):
                return " / ".join(
                    f"{'单' if k in ('v4', 'K15W') else ('快' if x.wallet == 0 else '慢')}{x.day} {x.px * 0.01:.2f}元 {'竞价' if x.direct else '盘中' + str(int(x.depth)) + '根'}"
                    for x in q.itertuples()
                )

            fields.append(
                {
                    "方案": LABELS[k],
                    "信号日": t.signal,
                    "证券": t.symbol,
                    "分支": "领涨" if t.leg == 0 else "突破",
                    "买入日": t.buy,
                    "结清日": t.sell,
                    "复权交易收益率": pct(t.ret),
                    "实付占买前净值": pct(t.part),
                    "账户对数贡献": t.growth,
                    "买入成交估算": desc(buy),
                    "卖出成交估算": desc(sell),
                    "未成交单数": int((o.px == 0).sum()),
                    "两端均竞价": "是" if t.both else "否",
                    "存在少于五根穿价": "是" if t.thin else "否",
                    "存在日界估值偏离首根": "是" if t.not_first else "否",
                }
            )
    return "\ufeff" + pd.DataFrame(fields).to_csv(
        index=False, float_format="%.10g", lineterminator="\n"
    )


def outputs():
    return {
        "ANNUAL.md": annual(),
        "EVIDENCE.md": core(),
        "candidates.csv": candidates(),
    }


def verify():
    grid.check()
    assert tuple(LABELS) == lib.ALL
    for stage in STAGES:
        a.compare(stage)
    for name, body in outputs().items():
        assert (ROOT / name).read_text(encoding="utf8") == body, name
    assert a.manifest() == json.loads(
        (ROOT / "checksums.json").read_text(encoding="utf8")
    )
    print("本轮表、代码与文档摘要一致")
