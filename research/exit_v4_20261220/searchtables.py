"""汇总八项参数试验边界及波幅退出机制。使用同一组合背景作差。"""

from . import family as experiments
from .materials import pack, pick, read, st
from .publication import begin, link_table, pc

LABELS = {
    "grid": "主网格",
    "expand": "扩买价与卖点",
    "clocks": "收盘状态",
    "sprint": "快慢交叉",
    "simple": "固定报价",
    "bridge": "快侧固定及慢侧减仓",
    "spread": "分散和分批",
    "balance": "重选突破",
}
RULES = {
    "full": "全部",
    "different": "上限不同",
    "one": "恰一侧预定第六日",
    "off": "两侧都不预定第六日",
    "spread": "严格分散",
    "free": "严格分散且不预定第六日",
    "loose": "宽分散",
    "away": "宽分散且不预定第六日",
}
MASK = (
    "到期",
    "盈减",
    "亏减",
    "盈亏减",
    "止损",
    "盈减加止损",
    "亏减加止损",
    "三项都开",
)
SCENES = dict(
    matched="主段",
    direct="撤代理",
    joint="联合",
    late="晚卖",
    joint_late="叠加",
    own3="各去前三",
    recent="2025-01-16 起",
    long="2020 起",
    early="2017–2022",
)


def scope():
    s = read("summary", "family").groupby("grid")["count"].sum()
    assert s.to_dict() == experiments.COUNT and s.sum() == 59484097
    return link_table(
        ["试验", "参数位置", "怎样交叉"],
        [
            [
                label,
                f"{s[k]:,}",
                {
                    "grid": "每侧 3 报价 × 30 卖法 × 6 期限，2 族各 540 × 540 × 23 档资金，完整交叉",
                    "expand": "领涨和突破先分组重跑，保留报价与持有日代表，随后两侧与资金交叉",
                    "clocks": "持有期限、时钟、分批及报价分层后代表交叉",
                    "sprint": "两侧互换快慢方向，采用本组报价及 23 档资金完整交叉",
                    "simple": "每侧 9 种原价退出 × 3 期限，3 档配比完整交叉",
                    "bridge": "2 族、9 种慢侧、4 种慢期限、4 种快期限、3 档资金完整交叉",
                    "spread": "两族定时与波幅减仓、三档分批、四组突破与三档配比",
                    "balance": "快慢领涨背景，交叉突破买价、提价、期限和回落阈值",
                }[k],
            ]
            for k, label in LABELS.items()
        ],
    )


def frontier():
    f = read("totals", "frontier").groupby("rule").sum(numeric_only=True)
    return link_table(
        ["限制", "总位置", "达 v4", "达双 K 四日", "达 G/K 四日"],
        [
            [
                name,
                *[
                    f"{int(x):,}"
                    for x in f.loc[k, ["volume", "v4", "Four_H_Kpair", "Four_H_G50"]]
                ],
            ]
            for k, name in RULES.items()
        ],
    )


def extremes():
    z = read("choices", "frontier")
    rows = []
    for tier in ("full", "different", "off", "free"):
        for fam in ("KK", "GK"):
            for goal in (
                ("gain", "sharpe", "score") if tier == "free" else ("gain", "sharpe")
            ):
                r = pick(z, rule=tier, family=fam, target=goal).iloc[0]
                rows.append(
                    [
                        fam,
                        RULES[tier],
                        dict(gain="收益", sharpe="夏普", score="综合")[goal],
                        r.grid,
                        pc(r.win),
                        st(r),
                        pc(r.day6),
                        pc(r.max_day),
                        pc(r.top3),
                    ]
                )
    return link_table(
        [
            "族",
            "限制",
            "最高项",
            "来源",
            "胜率",
            "收益 / 回撤 / 夏普",
            "第六日",
            "最集中日",
            "前三笔",
        ],
        rows,
    )


def effect(scope):
    a = read("surface", "control")
    pairs = pick(a, context="bridge")
    rows = []
    for share in (33, 50):
        for mode, label in SCENES.items() if scope else [("matched", "主段")]:
            f = pick(pairs, mode=mode, share=share)
            ref = pick(f, mask=0).set_index(["family", "quick", "slow", "level"])
            for mask in [7] if scope else range(1, 8):
                other = pick(f, mask=mask).set_index(ref.index.names)
                diff = other.select_dtypes("number") - ref.select_dtypes("number")
                assert len(diff) == 96 and not diff.isna().values.any()

                def delta(key, lower=False):
                    col = diff[key]
                    return f"{col.median() * (1 if key == 'sharpe' else 100):+.3f} / {int((col * (-1 if lower else 1) > 1e-9).sum())}"

                rows.append(
                    [
                        share,
                        label if scope else MASK[mask],
                        delta("gain"),
                        delta("win"),
                        delta("dd", True),
                        delta("sharpe"),
                        delta("top3", True),
                    ]
                )
    return link_table(
        [
            "减仓%",
            "场景" if scope else "开关",
            "收益",
            "胜率",
            "回撤",
            "夏普",
            "前三集中度",
        ],
        rows,
    )


def separate():
    z = read("marginal", "control")
    s = (
        pick(z, mode="matched", context="bridge")
        .groupby(["share", "item"])
        .mean(numeric_only=True)
    )
    rows = []
    for (share, k), a in s.iterrows():
        rows.append(
            [
                share,
                dict(first_gain="盈减", first_loss="亏减", hard_stop="止损")[k],
                f"{a.log:+.4f}",
                f"{a.sharpe:+.4f}",
                *[f"{v * 100:+.3f}" for v in (a.dd, a.win, a.top3)],
            ]
        )
    return link_table(
        ["减仓%", "作用", "累计对数增长", "夏普", "回撤差", "胜率差", "前三差"], rows
    )


def transfer():
    a = read("surface", "control")
    rows = []
    for kind in ("drift", "signal"):
        for family in ("KK", "GK"):
            b = pick(a, share=33, context=kind, family=family)
            for mask in (0, 1, 2, 4, 6, 7):
                g = pick(b, mask=mask).set_index("mode")
                r = g.loc["matched"]
                rows.append(
                    [
                        family,
                        "转弱" if kind == "drift" else "新信号",
                        MASK[mask] if mask else "原始",
                        pc(r.win),
                        st(r),
                        pc(r.top3),
                        st(g.loc["joint_late"]),
                        st(g.loc["own3"]),
                    ]
                )
    return link_table(
        [
            "族",
            "慢侧",
            "开关",
            "胜率",
            "收益 / 回撤 / 夏普",
            "前三",
            "叠加",
            "各去前三",
        ],
        rows,
    )


def report():
    return pack(
        [
            begin("哪些参数做过完整交叉，改变卖点的代价有多大"),
            "八组主段按参数位置计数。对固定网格中的报价、期限、卖法和本金档位按表交叉，扩展部分先分组筛选再交叉代表。对不同参数下完全相同的轨迹只需计算一次，但计数仍保留各自原位置。外层选择、压力、训练重放和相同策略的重复名称都不能当成新的独立样本。",
            scope(),
            "合计 59,484,097 个位置。报价覆盖领涨 0 至 200、突破 0 至 100 基点，领涨持有上限在各轮合计为 1 至 10 日，突破覆盖 2 至 6 日。测试到期、收盘固定止盈止损、回落、保本、波幅、按持有日分批、出现新首名、买入后转弱、强势延长等。固定本金从 5% 至 95%，并检验多种历史观察窗。各组参数范围不同，扩展组只交叉筛选出的代表。参见[主网格](GRID_PLAN.md)、[报价](EXPAND_PLAN.md)、[时钟](CLOCK_PLAN.md)、[快慢侧](FAST_PLAN.md)、[突破](BALANCE_PLAN.md)和[分批](SPREAD_PLAN.md)。",
            "追加的 [907 档资金](ALLOCATION.md) × 46 个账户、[慢侧分批](JOINT.md) 18,144 个位置与本页末的 1,400 个波幅设置均单列。下面的数量与边界仅限原八组，校正尾比包含扩展。",
            "## 同时达到四项指标",
            "每个基准单独比较，要求主估价累计收益、胜率与夏普都不低，最大回撤不高，允许完全相同。各行筛选互相重合。除全部外，均要求两侧领涨上限不同、每种状态两侧分配均在 25% 至 75%、平仓年化不少于 8 笔。",
            "预定第六日包括到期和定时分批。严格档要求前三笔对数贡献占比 ≤30%，领涨任何一个触发日龄累计金额占比 ≤40%，其中第六日 ≤25%。宽档依次为 35%、50%、35%。这里只排除显式定时，实际均可因止损或转弱等在第六日触发。金额按买入前整户净值归一。见[预先写明的界线](FRONTIER_PLAN.md)。",
            frontier(),
            matching(),
            "## 每个目标各自的历史上限",
            "本表的综合指主估价单一口径的组合评分。其他阶段的多情景选择与按年重选分别列示。[完整边界](frontier/choices.csv)另含回撤不超过 4% 或 5% 时的收益最高位置。此处的上限只对已测试过的参数位置成立。",
            extremes(),
            "## 减少一笔大赢家的权重与提高收益是两回事",
            "同一背景保持原始买价和突破参数。防守 K 做慢侧，另一侧限 1 至 4 日，慢侧限 5 至 8 日。双 K、G/K 各试四日配置幅度 0、15、25 点，共 96 组。这里的快慢角色和后面的双 K 5/7 各半相反。A 用信号日十日平均真实波幅百分比。盈减为复权收盘相对实际复权买入成本达到 +A，亏减为达到 −A，两者中先到的只减一次。止损为 −2A 卖掉未触发余量。到期与整仓条件优先，执行时间仍是下一交易日或之后。",
            "每格为候选减不提前退出的差值中位数 / 严格改善的组数。除夏普外单位都是百分点，回撤和前三笔的负数为改善。中位差与胜出次数衡量的不同，不应把重叠组数当作独立抽样。",
            effect(False),
            "单开盈减会削弱极少数大额利润，对应的波动也下降。单开亏减在这 96 个背景的主估价表现一致，但增益较小。为避免把三者的交互都算成最后打开的开关，枚举三项所有 6 种启用次序，逐项记加入后相对上一步的边际，先对次序后对 96 个背景平均。最后三列为百分点。计算用对数增长，可逐项相加，不能与前表中位数直接相加。",
            separate(),
            "### 三项同时开启再受执行压力",
            "各去前三分别在每个版本训练或评价段内挑自身前三个正贡献买日，同时拒买后重跑。其余规则一致。早期 2017–2022、长期及近期段各自空仓启动，不以主段的成交历史预热。比较这些差值时要同时看方向和稳定性。",
            effect(True),
            "33% 减仓在主段全部 96 组夏普升高，若所有卖单跳过第一应卖日，只剩 15 组升高。若在联合压力下再晚卖，只有 5 组。2017–2022 则有 24 组。不能把主段表现解释为长期稳定的止盈优势。",
            "### 交换快慢角色后移到 5/7",
            "改为本轮关注的原价 5/7 各半，防守 K 为快侧，K15W 或 G 为慢侧。波幅触发仅叠加到慢侧，表中减仓为 33%。例如双 K 转弱的单开亏减降到 594.45%，而未加时为 605.04%。仓位、退出规则与卖出时点的作用相互依赖。见[拆分约定](CONTROL_PLAN.md)和[重算校对](control/check.csv)。",
            transfer(),
            "本页所有收益仅为 2023-04-10 至 2026-12-04 或表中单列的历史窗口，未扣交易成本、容量、整手及本金影响。更多限制见[项目历史口径](../../docs/A21337_VALIDATION.md)。",
        ]
    )


def matching():
    m = read("matches", "ties")
    c = read("curves", "ties").query("id>=0")
    s = read("scenes", "ties")
    assert len(m) == 34 and m.id.nunique() == len(c) == 32 and c.curve.nunique() == 20
    assert m.better.value_counts().to_dict() == {0: 6, 2: 14, 3: 14}
    assert m.a_life.eq(6).all() and m.b_life.eq(6).all() and m.win.eq(0.8).all()
    assert m.day6.min() > 0.9244 and m.top3.min() > 0.3255
    rows = []
    for key, label in (
        ("matched", "主估价"),
        ("direct", "撤代理"),
        ("joint", "联合"),
        ("late", "晚卖"),
        ("joint_late", "叠加"),
        ("delay6", "第六日触发全晚一天"),
        ("delay_one", "只延长嘉澳环保上限"),
    ):
        p = pick(s, mode=key).set_index("id")
        r = p.loc[-1]
        q = p.drop(index=-1)
        all_ok = (
            (q.gain >= r.gain - 1e-9)
            & (q.sharpe >= r.sharpe - 1e-9)
            & (q.win >= r.win - 1e-9)
            & (q.dd <= r.dd + 1e-9)
        )
        rows.append(
            [
                label,
                st(r),
                pc(q.gain.min()),
                pc(q.gain.max()),
                int((q.gain > r.gain + 1e-9).sum()),
                int(all_ok.sum()),
            ]
        )
    return "\n\n".join(
        [
            "### 达到双 K 四日的 34 个位置还剩多少不同交易",
            "逐项复查，分别来自主网格 16、扩展 17、简化 1。6 个位置四项打平，14 个改善两项，14 个改善三项，全部胜率仍为 80%。按规则去重得到 32 套，按逐日净值再去重只剩 20 条路径，含原双 K 四日。两侧上限全部仍为 6 日，第六日实际触发占比 92.45% 至 100%，前三笔对数占比 32.55% 至 32.74%。没有一条解决了对第六日的依赖。",
            "各压力相对同一压力下的原双 K 四日。分母为 32 套参数，包含与基准净值相同者。第一列为收益 / 回撤 / 夏普。两种延后分别针对第六日触发的领涨指令，以及 2024-10-14 的单个领涨信号上限。",
            link_table(
                [
                    "情景",
                    "双 K 四日",
                    "最低收益",
                    "最高收益",
                    "收益严格更高",
                    "四项均达标",
                ],
                rows,
            ),
            "[全部命中位置](ties/matches.csv) · [相同净值归组](ties/curves.csv) · [逐项施压](ties/scenes.csv)",
        ]
    )
