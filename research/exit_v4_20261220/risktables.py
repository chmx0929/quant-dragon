"""按主估价、入场故障、各份卖出、分钟轨迹和仓位给出并排反证。"""

from __future__ import annotations

import pandas as pd

from . import allpaths as ap
from .materials import (
    CAND,
    KK,
    MAIN,
    PAIRS,
    G,
    Q,
    begin,
    get,
    named,
    num,
    pack,
    pc,
    pick,
    ratio,
    read,
)


def paired():
    a = pd.concat(
        [read("paired", k) for k in ["diagnosis", "pressure", "limits", "challenge"]],
        ignore_index=True,
    )
    assert not a.duplicated(["tag", "case", "objective"]).any()
    source = read("aliases", "limits").set_index("tag").tested.to_dict()
    w = pick(a, objective="dd").pivot(index="tag", columns="case", values="dd")
    w = w.loc[[source.get(k, k) for k in PAIRS]]
    w.index = PAIRS
    return w


def forecast():
    x = ap.overview()
    r = pick(ap.gather("risk", MAIN), origin=G, mode="matched")
    a, b = [pick(r, risk=name).set_index("tag") for name in ("same15", "15_242")]
    minute = get("intraday")
    d = read("depth").groupby(["tag", "action"], as_index=False).sum(numeric_only=True)
    u, v = [pick(d, action=k).set_index("tag") for k in ("buy", "sell")]
    s = {
        k: get("scenes", mode=k)
        for k in (
            "direct",
            "five",
            "eight",
            "joint",
            "late",
            "joint_late",
            "adverse",
            "onecent",
            "tick",
        )
    }
    proxy = get("proxy", proxy="first")
    uni = {k: get("unified", mode="matched", kind=k) for k in ("strict", "loose")}
    f = {
        k: get("fractional", mode="matched", trial=k, ratio=0.5)
        for k in ("buy", "sell", "both", "continuous", "thin")
    }
    fj = get("fractional", mode="joint", trial="both", ratio=0.5)
    pairs = paired()
    drop = {n: get("drop", mode="matched", trial="own" + str(n)) for n in (1, 3, 5, 10)}
    common = read("common")
    common = common[common.tag.eq(common.account)]
    common = {n: pick(common, trial=n).set_index("tag") for n in ("all", "old", KK)}
    worst = {
        n: get("worst", test=n, target="draw")
        for n in ("stock", "day", "two", "sale", "halt5")
    }
    tri = get("summary", "triple")
    tdays = get("worst", "triple", goal="dd")
    random = {
        k: get("random", mode="matched", label=k)
        for k in ("both", "cluster", "morning", "sell", "separate")
    }
    j = get("random", mode="joint", label="both")
    c = get("concentration", date="trigger_age", leg=0)
    actual = get("concentration", date="age", leg=0)
    aget = pick(read("age"), mode="matched")

    def age(i, n):
        return aget[(aget.tag == i) & (aget.age == n)].iloc[0]

    def timing(k):
        r = c.loc[k]
        t = actual.loc[k]
        return [
            f"{int(r.most)} / {pc(r.highest)}",
            pc(r.age2),
            pc(r.age6),
            f"{int(t.most)} / {pc(t.highest)}",
            pc(t.age6),
            f"{r.effective:.2f}",
            pc(x.loc[k].top1),
            pc(x.loc[k].top3),
        ]

    def bad(k):
        b = aget[aget.tag == k]
        m = b.loc[b.gain.idxmin()]
        return [
            ratio(x.loc[k]),
            ratio(age(k, 2)),
            ratio(age(k, 6)),
            f"{int(m.age)} / {pc(m.gain)}",
            pc(b.dd.max()),
        ]

    return [
        begin("风险、漏单与实际成交"),
        "区间为 2023-04-10 至 2026-12-04。双值均为累计收益 / 最大收盘回撤，分开标明的列除外。除写明按分钟重估或固定波动缩放外，每种故障都重走资金、持仓、成交、后续同股拦截和再买资格。各类极值可能来自不同日期，不能相加。[成交及估价限制](../../docs/A21337_VALIDATION.md)随全部收益一起适用。",
        "## 先看风险是否真的降低",
        "日收益包括现金空闲日。年化 242 日，夏普采用样本标准差和零无风险利率，索提诺用负收益平方的全样本均值开根，卡玛为年复合增长除以全段收盘最大回撤。尾部日均值见原表 es。平均持股指日终持股市值占净值的全段均值。组合收盘仓位可随价格涨跌，单侧的 62.5% 是新单冻结上限。",
        named(
            MAIN,
            [
                "平均持股",
                "年化波动",
                "夏普",
                "索提诺",
                "卡玛",
                "最差一天",
                "收盘回撤",
                "分钟回撤",
                "同分钟不利",
            ],
            lambda k: [
                pc(x.loc[k].mean_gross),
                pc(x.loc[k].vol),
                num(x.loc[k].sharpe),
                num(x.loc[k].sortino),
                num(x.loc[k].calmar),
                pc(x.loc[k].worst),
                pc(x.loc[k].dd),
                pc(minute.loc[k].minute_dd),
                pc(minute.loc[k].worst_dd),
            ],
        ),
        "分钟收盘按当日各笔份额及先后顺序重建，最不利列允许同一分钟先高再低。不能由日终回撤推断盘中止损能兑现。[分钟核验](challenge/intraday.csv)与[分钟处理](evidence.py)。",
        "## 在同风险附近重比",
        "第一组把全段每日简单收益乘 15% / 实际年化波动，可能隐含杠杆，只用来排除简单加仓。第二组从过去最多 242 个交易日的模型波动估算，满 121 日、收盘空仓及出现新单时才留现金，比例不放大。未满按原仓。第二组的实际波动不一定等于 15%。不把任一口径加入正式交易。",
        named(
            MAIN,
            [
                "事后倍率",
                "事后 15% 收益 / 回撤",
                "历史留现平均",
                "留现后波动",
                "留现后收益 / 回撤",
                "留现后夏普",
            ],
            lambda k: [
                num(a.loc[k].scale),
                ratio(a.loc[k]),
                pc(b.loc[k].scale),
                pc(b.loc[k].vol),
                ratio(b.loc[k]),
                num(b.loc[k].sharpe),
            ],
        ),
        "## 领涨何时触发，哪天实际卖掉",
        "以买入日为第 1 日。按各侧原始成本占买入前整户净值的比率，乘每批实卖的原股数占比，再在已清的领涨交易间归一。最集中列为持有日序号 / 资金占比。有效日数为各日份额平方和的倒数。前一笔、前三笔为合并后收益贡献最大的交易占全段对数增长的比重，包含突破。v4、W、K15W 以及原均衡第 6 日触发占比分别为 "
        + "、".join(pc(x.loc[k].trigger6) for k in MAIN[:4])
        + "。",
        named(
            CAND,
            [
                "触发最集中",
                "第 2 日触发",
                "第 6 日触发",
                "实卖最集中",
                "第 6 日实卖",
                "有效触发日数",
                "第一笔",
                "前三笔",
            ],
            timing,
        ),
        "### 只推迟某一天龄新触发的全部领涨卖单",
        "把首个应卖日和提价窗口同时向后移动一天。依次检验持有第 1 至第 10 天的全部领涨信号，找出使收益最低的日龄和各次试验的最坏回撤。另一种压力是第一天报单失败、提价期继续流逝，见后面的晚卖列。[各日龄原表](challenge/age.csv)。",
        named(
            CAND,
            ["原方案", "延第 2 日", "延第 6 日", "最弱日龄 / 收益", "最大回撤"],
            bad,
        ),
        "## 赢家集中与错过机会",
        "按每笔持仓每日损益在整户对数净值变化中的贡献排序。依次拒绝各自最赚钱的原买日，双方均不能开该笔仓。另对所有策略使用相同日期，分别取七个旧方案和 50 个重点标签中各自前三笔的并集。此处及任意漏单均为后验诊断，不得用于排除未来股票。",
        "旧组并集含 "
        + str(common["old"].loc[Q]["days"])
        + "。50 标签并集含 "
        + str(common["all"].loc[Q]["days"])
        + "。各列比较重放后的累计收益。两套策略各自前三的并集逐对记录在 [challenge/detail.zip](challenge/detail.zip) 的 common.csv。",
        named(
            MAIN,
            [
                "前三占比",
                "去各自第 1",
                "去各自前 3",
                "去各自前 5",
                "去各自前 10",
                "去旧组共同日期",
                "去全部并集",
            ],
            lambda k: [
                pc(x.loc[k].top3),
                *[pc(drop[n].loc[k].gain) for n in (1, 3, 5, 10)],
                pc(common["old"].loc[k].gain),
                pc(common["all"].loc[k].gain),
            ],
        ),
        "### 对 134 个机会日任意漏买一天、两天或三天",
        "单股整段指该证券所有买单失效。三日穷举 392,084 种，包括原路径未成交的机会日。任一拒单都可能腾出账户、改变后续资金和原先无法下的订单。前六列均为最大回撤。95 分位是等权列举分布，不是漏买概率。[三日全表](triple/summary.csv)与[极值日期](triple/worst.csv)。",
        named(
            MAIN,
            [
                "单股整段",
                "任一日",
                "任两日",
                "三日 95 分位",
                "三日最差",
                "三日最低收益",
                "三日最差回撤对应买日",
            ],
            lambda k: [
                *[pc(worst[n].loc[k].dd) for n in ("stock", "day", "two")],
                pc(tri.loc[k].dd_p95),
                pc(tri.loc[k].dd_max),
                pc(tri.loc[k].gain_min),
                tdays.loc[k]["days"],
            ],
        ),
        "### 卖单与买卖同时故障",
        "逐日拒绝卖单、任意两个交易日的卖单、任一买日与任一卖日（可同日）、连续五天买卖失联。用所有交易日作日历，包含因前次故障而新增的订单。只列最坏回撤。原单仓与带补充仓版本无双故障重算，标为缺项。",
        named(
            MAIN,
            ["错卖一天", "错卖两天", "买卖各一天", "连续五天"],
            lambda k: [
                pc(worst["sale"].loc[k].dd),
                pc(pairs.loc[k].sells) if k in pairs.index else "—",
                pc(pairs.loc[k].mix) if k in pairs.index else "—",
                pc(worst["halt5"].loc[k].dd),
            ],
        ),
        "## 成交证据与整日延迟",
        "各账户的票据数按侧、份额和日期分别计数。实际报单时同日同证券同价部分可合并。代理为 2025-01-16 前有开盘代理的成交，直接为直接竞价，薄弱为非开盘成交且不足五根分钟穿价。未成数含重试。买侧与卖侧以斜杠分开。[成交证据](challenge/depth.csv)和[逐单明细](orders.csv)。",
        named(
            MAIN,
            ["买卖委托", "未成", "直接", "代理", "盘中", "薄弱", "缺分钟"],
            lambda k: [
                f"{u.loc[k, n]}/{v.loc[k, n]}"
                for n in (
                    "orders",
                    "failed",
                    "direct",
                    "proxy",
                    "intraday",
                    "thin",
                    "missing",
                )
            ],
        ),
        "撤代理保留已直接验证开盘，其余用可达不利价。五根要求盘中成交的分钟穿价证据。联合压力还撤代理、拒绝缺证、开盘不利一分且受限价和当日区间约束。晚卖只跳过第一应卖日。叠加指联合压力再晚卖。两者对各笔延迟与后续入场均有影响。[17 种情景](challenge/scenes.csv)。",
        named(
            MAIN,
            ["主估价", "撤代理", "五根", "联合", "晚卖", "叠加"],
            lambda k: [
                ratio(x.loc[k]),
                *[
                    ratio(s[n].loc[k])
                    for n in ("direct", "five", "joint", "late", "joint_late")
                ],
            ],
        ),
        "首分钟取早期开盘第一根有效分钟可达的不利价。多穿一分要求买时最低价严格低于买限减一分，卖时最高价严格高于卖限加一分。不利一分在原有开盘估价上向不利方向移动一分，受日内区间和委托限价保护。全日不利则不优先采用开盘。统一价仅当两侧当晚各有同股订单时，统一采用更低或更高的买限，不根据后续是否成交来改价。新规则会改变后续交易。[合并报价明细包](challenge/detail.zip)中的 unified.csv。",
        named(
            MAIN,
            [
                "首分钟",
                "多穿一分",
                "不利一分",
                "八根",
                "全日不利",
                "统一低限",
                "统一高限",
            ],
            lambda k: [
                ratio(proxy.loc[k]),
                *[ratio(s[n].loc[k]) for n in ("onecent", "tick", "eight", "adverse")],
                *[
                    ratio(uni[n].loc[k]) if k in uni[n].index else "—"
                    for n in ("strict", "loose")
                ],
            ],
        ),
        "## 部分成交和随机漏单",
        "首次可成交时只做一半。买单余量失效，卖单未成部分从次日继续挂，不释放未清侧。原均衡的补充仓另有约束，未用普通单仓替代。非开盘只改变没有采用开盘估价的部分。薄弱只改缺少直接开盘且不足五根的成交。[各比例明细](challenge/fractional.csv)和[原约定](PARTIAL_PLAN.md)。",
        named(
            [k for k in MAIN if k != "Original"],
            ["仅买半", "仅卖半", "两端各半", "仅非开盘", "仅薄弱", "联合加各半"],
            lambda k: [
                *[
                    ratio(f[n].loc[k])
                    for n in ("buy", "sell", "both", "continuous", "thin")
                ],
                ratio(fj.loc[k]),
            ],
        ),
        "每组 2,048 个模拟日历，随机种子固定。同日共同故障为每交易日 10% 同时拒绝买卖，独立线路为各侧分别 10%。持续故障为 2% 的起始概率，连续五日。各情景第一项为收益中位数，第二项为收盘回撤 95 分位。两者可能来自不同运行。假设没有真实故障率标定。[随机日历结果](challenge/random.csv)。",
        named(
            MAIN,
            ["共同", "持续", "独立", "联合再共同"],
            lambda k: [
                *[
                    f"{pc(v.loc[k].gain_median)} / {pc(v.loc[k].dd_p95)}"
                    if k in v.index
                    else "—"
                    for v in [random["both"], random["cluster"], random["separate"], j]
                ]
            ],
        ),
        "上述各项都不扣交易费用，不限制资金、容量或整手。模拟触价证据不能代替真实晨核成功、排队顺序、实盘成交数量与券商回执。",
    ]


def risk():
    return pack(forecast())
