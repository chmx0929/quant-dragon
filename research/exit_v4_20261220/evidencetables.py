"""把资金和卖点的证据分开列示。这里使用的赢家、漏单、重抽样均不得进入委托。"""

from __future__ import annotations

import pandas as pd

from . import extended as ext
from .materials import (
    CAND,
    GK,
    KK,
    MAIN,
    G,
    begin,
    get,
    link_table,
    named,
    num,
    pack,
    pc,
    pick,
    ratio,
    read,
    st,
)
from .publication import SELECTED

PRIME = (*MAIN, *SELECTED[:5], "P_10_25_75", "P_10_Q_GK_even")
CLOCKS = (
    "Walk_M_{}_main",
    "Walk_X_{}_main",
    "Walk_C_{}_main",
    "R_{}_away_staged",
    "BR_{}_nosix_staged",
    "SR_{}_free_staged",
    "SR_{}_spread_staged",
    "SR_{}_spread_grow",
)
STEPS = ("sequence", "portfolios", "limits", "route", "funds", "joint", "roll")


def yearly():
    v = ext.overview()
    rows = []
    for tag in CLOCKS:

        def stats(k):
            r = v.loc[tag.format(k)]
            return f"{pc(r.win)} / {st(r)}"

        rows.append([tag.replace("{}", "族"), stats("KK"), stats("GK")])
    return link_table(
        [
            "训练后向前执行",
            "双 K 胜率 / 收益 / 回撤 / 夏普",
            "G/K 胜率 / 收益 / 回撤 / 夏普",
        ],
        rows,
    )


def periods():
    y = pick(ext.gather("annual", MAIN), year=0, mode="matched")
    parts = {
        i: pick(y, origin=i).set_index("tag") for i in [20110101, 20200101, G, 20250116]
    }
    return named(
        MAIN,
        ["2011–2016", "2020 起", "注册制后", "2025-01-16 起", "近期胜笔", "近期夏普"],
        lambda k: [
            *[ratio(z.loc[k]) for z in parts.values()],
            f"{parts[20250116].loc[k].w}/{parts[20250116].loc[k].n}",
            num(parts[20250116].loc[k].sharpe),
        ],
    )


def cold(keys=PRIME):
    f = pd.concat([read("cold", source) for source in STEPS], ignore_index=True)
    a = (
        pick(f, mode="matched", period="year", ref=KK)
        .drop_duplicates("tag")
        .set_index("tag")
    )
    re = read("aliases", "limits").set_index("tag").tested.to_dict()

    def row(tag):
        r = a.loc[re.get(tag, tag)]
        assert r.starts == 33
        return [
            int(r.positive),
            int(r.gain_ok),
            int(r.dd_ok),
            int(r.win_ok),
            int(r.sharpe_ok),
            pc(r.gain_median),
            pc(r.worst_gain),
            pc(r.worst_dd),
        ]

    return named(
        [k for k in keys if k != KK],
        [
            "正收益",
            "收益更高",
            "回撤更小",
            "胜率更高",
            "夏普更高",
            "收益中位",
            "最低收益",
            "最大回撤",
        ],
        row,
    )


def uncertainty(base):
    b = pd.concat([read("relative"), read("relative", "adversary")])
    c = get("correction", "control", base=base, metric="sr")
    e = (
        pick(b, base=base, mode="matched", block=3)
        .drop_duplicates("tag")
        .set_index("tag")
    )

    def row(tag):
        r = e.loc[tag]
        t = c.loc[tag]
        return [
            pc(r.gain_up),
            pc(r.dd_up),
            pc(r.win_up),
            pc(r.sharpe_up),
            f"{num(r.sharpe_p025)} 至 {num(r.sharpe_p975)}",
            int(t.positive),
            f"{t.solo:.4f}",
            f"{t.corrected:.4f}",
        ]

    return named(
        [k for k in PRIME if k != base],
        [
            "收益胜出",
            "回撤胜出",
            "胜率胜出",
            "夏普胜出",
            "夏普差中间 95%",
            "正季度数",
            "单项尾比",
            "校正尾比",
        ],
        row,
    )


def days():
    s = pick(read("single_shift"), side="both")
    info = ext.overview()

    def row(tag):
        z = s[s.tag == tag]
        x = z.loc[z.gain.idxmin()]
        return [
            pc(info.loc[tag].gain),
            int(x.signal),
            x.symbol,
            f"{x.delta:+}",
            pc(x.gain),
            pc(z.dd.max()),
        ]

    return named(
        CAND, ["原收益", "最弱信号日", "证券", "上限改动", "最低收益", "最高回撤"], row
    )


def stages():
    names = {
        "horizon": "先改为固定 5/7",
        "amplitude": "K 累计绝对波动",
        "other_clock": "另一侧收盘状态",
        "leader": "K 领涨买价",
        "breakout_and_lift": "K 突破及提价",
        "allocation": "资金分配",
    }
    v = pick(read("effects", "route"), mode="matched", family="KK")
    pairs = [pick(v, end=k).set_index("effect") for k in ["gain", "score"]]
    return link_table(
        ["变化项", "波动转弱收益", "回撤", "夏普", "新信号收益", "回撤", "夏普"],
        [
            [
                title,
                *[
                    y
                    for x in pairs
                    for y in (
                        f"{100 * x.at[effect, 'gain']:+.2f}",
                        f"{100 * x.at[effect, 'dd']:+.2f}",
                        f"{x.at[effect, 'sharpe']:+.3f}",
                    )
                ],
            ]
            for effect, title in names.items()
        ],
    )


def ranges():
    b = get("ranges", mode="matched")
    u = get("ranges", mode="joint_late")

    def row(k):
        r = b.loc[k]
        return [
            int(r.n),
            pc(r.gain_center),
            pc(r.gain_median),
            pc(r.gain_min),
            pc(r.dd_max),
            r.gain_weak,
            pc(u.loc[k].gain_min),
            pc(u.loc[k].dd_max),
        ]

    return named(
        CAND,
        [
            "邻居数",
            "中心收益",
            "中位收益",
            "最低收益",
            "最高回撤",
            "最弱改动",
            "叠加最低收益",
            "叠加最高回撤",
        ],
        row,
    )


def thresholds():
    a = pd.concat([read("threshold", "route"), read("threshold", "funds")])

    def row(k):
        r = pick(a, tag=k, mode="matched")
        assert len(r) == 24
        b = pick(a, tag=k, mode="joint_late")
        return [
            pc(r.gain.min()),
            pc(r.gain.median()),
            pc(r.gain.max()),
            pc(r.dd.max()),
            num(r.sharpe.min()),
            pc(b.gain.min()),
            pc(b.dd.max()),
        ]

    return named(
        a.tag.unique(),
        [
            "最低收益",
            "中位收益",
            "最高收益",
            "最高回撤",
            "最低夏普",
            "叠加最低收益",
            "叠加最高回撤",
        ],
        row,
    )


def history():
    p = pd.concat([read("prefix", k) for k in STEPS])
    check = read("verify", "accounts")
    assert p.mismatch.sum() == 0
    return (
        f"旧账共 {len(check)} 组年度与日净值交叉对照，日净值最大误差 {check.daily_error.max():.2g}，年度字段最大误差 {check.annual_error.max():.2g}。"
        f"七轮逐日截断累计 {len(p) // 2} 个账户检查项，主估价与联合压力各 {p.cuts.iloc[0]} 个终点，合计 {p.cuts.sum():,} 次、{p.rows.sum():,} 个前缀日，差异 {p.mismatch.sum()}。"
        "同一交易规则可能重复命名。截断检查针对已生成的日行情带和账户路径。另在 138 个截点单独重算波幅、历史信号密度并抽检上游特征，逐笔核对 309 个有效跳空窗口。同群截止 T−1。沪深日内量价只用于拟定限价后的估值与当日收盘信号。"
    )


def document():
    return pack(
        [
            begin("六日依赖、再开仓和选择偏差"),
            "重点是分清可下单的日终规则、在已看行情上挑出的参数和以后能否复现。所有金额均为净值比例，未扣成本或容量。样本与[项目验证限制](../../docs/A21337_VALIDATION.md)一致。",
            "## 第 6 日的影响会沿持仓往后传",
            "双 K 四日与 G/K 四日在 2024-10-14 收盘选择嘉澳环保，15 日买入，第 6 个持有日为 22 日，23 日卖出，当晚才有资格选择怡亚通，24 日买入、11 月 1 日清仓，合并个股收益约 46.45%。在双 K 四日中该笔约占整段对数增长 10.97%。若仅对嘉澳环保两侧上限各延一天，双 K 四日累计从 906.97% 降到 643.72%，G/K 四日从 742.06% 降到 547.71%。一笔小亏的出场时点改变了后面整串机会，并非六日卖出本身有稳定溢价。",
            "双 K 5/7 各半在 22 日清掉嘉澳环保，同日晚间选择振江股份，23 日已买入，当晚两侧都未腾空，错过怡亚通。随后接到恩捷股份、海南发展等交易。该方案对任何单个领涨信号改上限一日的最坏损失已小得多。交易日与净值贡献可在[逐笔表](trades.csv)筛选，触发在[委托表](orders.csv)。",
            "### 每次只改一个信号的持仓上限",
            "同一天两侧领涨上限同时提前或推迟一日，其余卖点不动。最低收益和最大回撤可能来自不同试验。这与[按触发日龄推迟](RISK.md)属于两个问题，提前退出若先于期限，改上限可能无效。",
            days(),
            "## 先变期限，再拆五项",
            "原双 K 四日的两侧领涨上限从 6/6 换为 5/7，保留原报价和原四日分配，收益只有 587.80%，回撤 5.70%，夏普 2.866。以下先计此项，再把累计波动、另一侧时钟、领涨报价、突破与提价、资金配比的 32 个组合按所有加入顺序平均增量。收益与回撤均为百分点，回撤负号表示回撤缩小。[组合及分解](route/effects.csv)中两套终点为双 K 5/7 波动转弱和新信号。存在交互，不是能逐次独立兑现的收益。",
            stages(),
            "累计波动能提前回收仓位，压低风险的同时也会提前离开上涨趋势。三日转弱或机会退出对两个终点有不同价值。第一行的损失远大于后续细调带来的收益。配比的额外影响见[资金拆分](ALLOCATION.md)。",
            "## 单项改参",
            "只改一个设置或一起改两侧持有期限，另动买入折价、突破天数及回落、提价、分批幅度和资金。邻居去重，中心另列。叠加为联合成交压力再晚卖。每列只在对应邻域中取极值。[相邻参数](limits.py)与[结果](challenge/ranges.csv)。",
            ranges(),
            "以 5、10、15、20 日波幅窗口配 0.5、0.75、1、1.25、1.5、2 倍阈值，共 24 个位置。买日至当日的绝对收益累计只看收盘及复权成本。表内没有重新把极值用作信号。",
            thresholds(),
            "## 随时间改变的表现",
            "每个起点均独立空仓和空的最近成交历史，行情统计可用起点前的历史。以下双值为区间收益 / 收盘回撤。2011 至 2016 是另一份早期档，早期股票范围、市场情绪和分钟数据可比性较弱。2025-01-16 起进入直接竞价证据较多的时期，实际成交仍不能保证。不同长度的累计收益不能作年化比较。",
            periods(),
            "### 起点每月后移",
            "从 2023-04-10 起以及此后各月首个交易日开始，保留有完整 242 日的 33 个窗口。逐一空仓重启，包括只有很少成交的年份。与双 K 四日逐窗严格比较，平局不计胜。窗口高度重叠，不能当成 33 次独立试验。分段资金规则沿原生效日历，不在各窗口重新训练。",
            cold(),
            "### 真正按先后顺序选择买卖点",
            "初次训练为 2017–2022，并在 2023-04-10 时开始。第二次只用注册制起至 2024 年末，用于 2025 年。第三次加入 2025 年，用于 2026 年。已有交易保留开单时的原卖法。部分扩展组另测每年用过去三年、五年或不断扩大的训练窗。2017 年首批分钟数据缺口会让按缺证不卖的联合口径两侧均无法完成一笔交易，仅该训练段用撤代理、可查分钟时至少五根代替联合评分，详见[缺证说明](GRID_PLAN.md)。",
            yearly(),
            "Walk 的 M、X、C 分别是主网格、扩报价、收盘时钟。R 是精简组，BR 为快慢搭配，SR 为含集中度门的组合。staged 走三段，grow 按扩展窗重选。严格分散及不预设第 6 日的严格分散组各有 17 个训练窗中的 13 个找不到达标者，按[既定规则](SPREAD_PLAN.md)回退，不能把回退当成通过。原两轮保存 888 处选择和生效记录，有 61 处仍持有旧股。[首轮](sequence/switches.csv)与[后续](portfolios/switches.csv)。",
            "## 可信度与统计边界",
            history(),
            "上述检查能查出订单偷用后续行情、部分回款提前记入买入资金、跨年重算旧单等常见错误。不能保证原始股票主档、公告首次披露时间、调查结案、解禁日或历史同群完全无遗漏，早期估价用到开盘代理。所有参数族都已反复接触注册制后数据。分段重选、早期冻结、近期重启及删单都不能恢复盲测。[复现步骤](REPRODUCE.md)。",
            "### 同期月度轨迹与季度共同换号",
            "45 个自然月，相同日期同时取 3 个月循环块，10,000 次。胜出为重排后严格更好，未重建顺序改变后的新委托。夏普差取候选减基准，前四列是反事实重排的比例，不是将来胜出的概率。另有 1 和 6 个月版本。[试验约定](INFERENCE_PLAN.md)。",
            "尾比另按 15 个季度的标准化收益贡献计算。每个策略使用自己全段固定的年化波动尺度，正季度为该项差大于零的季度数。32,768 种共同换号下，单项列看该候选，校正列看同组搜索里最大的差，纳入八组原参数、41,722 个单独改变资金的试验、18,144 个分批局部搭配、1,400 个减仓对照和 940 个账户标签。季度可交换和符号对称是假设，未覆盖所有历史探索，也不是对交易成本或参数误差的修正。",
            "#### 相对双 K 四日",
            uncertainty(KK),
            "#### 相对 G/K 四日",
            uncertainty(GK),
            "#### 相对线上 v4",
            uncertainty("v4"),
            "即使某个回看夏普差在单项比较中尾比较小，考虑从很多组合中挑选之后也不能据此认定可重复超额。尤其是 5/7 方向和资金比例，使用当时资料计算当天的订单，选择研究方向却已知道后来的大赢家。两件事须分开评价。",
        ]
    )
