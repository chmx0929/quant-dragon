"""便于快速阅读的同口径比较表。指标独立从全量日账与反证表取值。"""

import pandas as pd

from . import finalbook as fb
from . import publication as pub
from .materials import ST, UG, US, G, Q, get, named, num, pack, pick, ratio, read, st

TAGS = (
    *pub.d.OLD,
    Q,
    "J_KK_part50",
    "J_GK_part50",
    "P_5_50_75",
    "P_10_50_75",
    "P_all_walk_Q_KK_even",
    US,
    UG,
    ST,
    "J_KK_split_family",
    "L_KK_seven_walk",
    "L_KK_all_walk",
)


def load(key, **args):
    data = pd.concat(
        [
            read(key, source)
            for source in ("challenge", "adversary", "jointcheck", "rollcheck")
        ]
    )
    return pick(data, **args).drop_duplicates("tag").set_index("tag").loc[list(TAGS)]


def files(annual):
    y = annual.set_index(["tag", "year"])
    main = fb.overview()
    reference = get("tail", "rollcheck")
    reserve = pick(fb.gather("risk", TAGS), origin=G, risk="15_242").set_index("tag")
    early = pick(
        fb.gather("annual", TAGS), origin=20110101, mode="matched", year=0
    ).set_index("tag")
    late = load("scenes", mode="late")
    joint = load("scenes", mode="joint")
    combo = load("scenes", mode="joint_late")
    omit = load("drop", mode="matched", trial="own3")
    minute = load("intraday")
    severe = get("evidence", "universecheck", source="none", scope="wide")
    triples = (
        pd.concat(
            [
                read("summary", "triple"),
                read("summary", "miss"),
                read("triple_summary", "jointcheck"),
            ]
        )
        .drop_duplicates("tag")
        .set_index("tag")
    )

    def primary(t):
        r = main.loc[t]
        return [
            f"{int(r.w)}/{int(r.n)}",
            pub.pc(r.win),
            pub.pc(r.gain),
            pub.pc(r.dd),
            num(r.sharpe),
            pub.pc(r.vol),
            pub.pc(r.top1),
            pub.pc(r.top3),
            pub.pc(r.trigger6),
            pub.pc(r.sale6),
        ]

    def years(t):
        return [
            " / ".join(pub.pc(r[v]) for v in ("win", "gain", "dd"))
            for r in [y.loc[(t, i)] for i in [2023, 2024, 2025, 2026]]
        ]

    def compare(t):
        return [
            pub.pc(minute.at[t, "worst_dd"]),
            ratio(omit.loc[t]),
            *[ratio(z.loc[t]) for z in (joint, late, combo, severe)],
            pub.pc(triples.loc[t].dd_max) if t in triples.index else "—",
        ]

    def risk(t):
        return [
            st(reference.loc[t]),
            st(reserve.loc[t]),
            pub.pc(reserve.at[t, "vol"]),
            st(early.loc[t]) if t in early.index else "—",
        ]

    return {
        "COMPARE.md": pack(
            [
                pub.begin("七项指定对照和十二个研究候选"),
                "所有账户自 2023-04-10 空仓启动，连续 887 个交易日至 2026-12-04。按两侧同日同股合并后的最后卖出日归属胜负，逐日记现金和残仓，未扣成本、容量、整手和本金影响。主估价含早期竞价代理。按 v4 规则重算的日期范围与飞书 107 笔历史页不同，不能混为实盘记录。参见[历史限制](../../docs/A21337_VALIDATION.md)。",
                "## 分年度",
                "每格依次为胜率 / 年内复合收益率 / 年内最大收盘回撤。2023 只含 4 月 10 日起，2026 到 12 月 4 日，年初重设回撤高点，持股和历史保留。各年末自起始日的累计收益和笔数另见[逐年表](ANNUAL.md)或[完整导出](annual.csv)。",
                named(TAGS, ["2023 部分", "2024", "2025", "2026 部分"], years),
                "## 注册制后全段",
                "最大笔和前三笔按交易对数组合增长归因。第六日按实际已清仓领涨的买入金额相对当时整户净值计，分批按股数占比拆分。原四日版第 6 日收盘触发，最早第 7 个交易日才尝试卖，买入日计第 1 日。",
                named(
                    TAGS,
                    [
                        "胜/平",
                        "胜率",
                        "累计收益",
                        "回撤",
                        "夏普",
                        "年化波动",
                        "最大笔",
                        "前三笔",
                        "第六日触发",
                        "第六日卖出",
                    ],
                    primary,
                ),
                "## 同一执行压力",
                "分钟逆序为分钟内先高后低的保守估计。去前三按每个方案各自的三大盈利来源同时拒买再重跑。组合压力包含撤代理、增加分钟证据要求与开盘价不利一分。晚卖让每个卖单首日不执行。叠加为两者同时。宽拦采用另外的极端条件，撤销全部开盘优价、有证据时要求五根穿价，并对 15 个有历史标题的拟买日一律不买。均不声称等价于真实冲击成本。最后一列为任意三天同时失去买入机会的最深回撤，顺序重选的两项未另作该穷举。双数为累计收益 / 最大回撤。",
                named(
                    TAGS,
                    [
                        "分钟逆序回撤",
                        "去前三",
                        "联合",
                        "晚卖",
                        "叠加",
                        "宽拦撤开盘",
                        "漏三日最深回撤",
                    ],
                    compare,
                ),
                "## 单位风险和时期依赖",
                "三数为累计收益 / 最大回撤 / 夏普。2025 年初至截止日延续前期历史。风险收缩只用过往净值控制资金，目标年化 15%，仅在全空后调整，未满 121 个交易日不缩仓，观察至多 242 个交易日，不加杠杆，实际波动仍可能超过目标。[风险口径与更完整比较](RISK.md)。早期另从 2011 年初空仓，至 2016 年末。依赖之后年份重选的账户不倒填。",
                named(
                    TAGS,
                    [
                        "2025 年初至截止日",
                        "历史波动约束后",
                        "约束后实际年化波动",
                        "2011–2016",
                    ],
                    risk,
                ),
            ]
        )
    }
