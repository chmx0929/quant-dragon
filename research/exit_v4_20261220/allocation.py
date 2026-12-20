"""比较两侧独立贡献、调拨时机和部分失联的敏感性。"""

from __future__ import annotations

from . import extended as ext
from .materials import (
    CAND,
    GK,
    KK,
    ST,
    UG,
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
    st,
)
from .publication import (
    ALL,
    EXTRA,
    NAMES,
    SELECTED,
    csv,
    labeled,
    link_table,
    rank,
)

MOVE = "P_all_walk_Q_KK_even"
ROT = (
    *SELECTED,
    "P_5_25_75",
    "P_20_25_75",
    "P_5_50_75",
    "P_20_50_75",
    "P_10_Q_KK_signal",
    "P_10_Q_GK_signal",
)
TIMED = (
    KK,
    GK,
    UG,
    "Q_KK_drift",
    "Q_KK_signal",
    ST,
    MOVE,
    SELECTED[1],
    SELECTED[3],
    "P_10_50_75",
    "P_10_25_75",
    "P_10_Q_GK_even",
)


def arms():
    z = read("annual", "sleeves")
    a = pick(z, mode="matched", year=0)
    rows = {k: g.set_index("tag") for k, g in a.groupby("allocation")}
    u = get("overlap", "sleeves", mode="matched")
    s = pick(read("contribution", "sleeves"), year=0)
    f = s.pivot_table(
        index="tag", columns="stage", values="portion", aggfunc="sum", fill_value=0
    )
    h = s.pivot_table(
        index="tag", columns="shared", values="portion", aggfunc="sum", fill_value=0
    )
    g = s.pivot_table(
        index="tag", columns="wallet", values="portion", aggfunc="sum", fill_value=0
    )
    vols = ext.overview()
    return [
        begin("第二套单仓和资金调拨分别做了什么"),
        "全段为 2023-04-10 至 2026-12-04，按[原成交假设](METHOD.md)从空仓开始。下列对照先固定选股、买价和卖法，只改变账户构成或资金。侧别顺序见[参数表](POLICIES.md)。三值均为累计收益 / 最大收盘回撤 / 年化夏普，双值为累计收益 / 最大收盘回撤。",
        "## 两侧分别跑",
        "单独运行时每侧用全部本金起步，不会被另外一侧的同股仓位阻拦。本侧仍受原分支预算和上限控制。初始各半后不动指不再调拨，定期各半只在双方空仓且将发出新单时复位。原方案采用各自既定分配。两侧收益不能直接相加。",
        named(
            CAND,
            ["左单仓", "右单仓", "初始各半后不动", "空仓时各半", "原方案"],
            lambda k: [
                st(rows[t].loc[k])
                for t in ["left", "right", "drift", "equal", "original"]
            ],
        ),
        "### 共同持仓与机会",
        "在场包括实际买卖当日。相关性按组内两侧的逐日收益计算，均不把本金调拨算作收益。共同买为同日同股同时成交。仅一侧包括一边尚未释放、风控不一致和只有一张报价成交。双 K 5/7 各半的 60 笔中，46 笔同日买入相同股票。两个账户仍共担很大一部分个股隔夜跳空风险。",
        named(
            CAND,
            [
                "左买",
                "右买",
                "共同买",
                "仅一侧",
                "在场日",
                "同股在场",
                "不同股在场",
                "全日相关",
                "在场相关",
                "同时在场相关",
            ],
            lambda k: [
                *[
                    int(u.loc[k, t])
                    for t in (
                        "left",
                        "right",
                        "common",
                        "single",
                        "occupied",
                        "same",
                        "different",
                    )
                ],
                *[num(u.loc[k, t]) for t in ("r_full", "r_held", "r_both")],
            ],
        ),
        "### 每一笔对数增长归哪一侧、哪一阶段",
        "日内先按各持仓当日损益分摊整户对数净值变化，再按买入日合并。整户当日净损益为零时取昨日净值倒数的极限。买日列是全部交易从实际买入至买日收盘的贡献之和除以全段对数增长，不能解释为一次交易的收益率。持有、部分卖、清仓按每一侧独立分组。部分卖日的贡献还含未卖部分盯市。每组的尾数可能受四舍五入影响。",
        named(
            CAND,
            [
                "左侧",
                "右侧",
                "仅单边买",
                "买日",
                "纯持有",
                "部分卖日",
                "各侧清仓日",
                "领涨",
            ],
            lambda k: [
                pc(g.loc[k, 0]),
                pc(g.loc[k, 1]),
                pc(h.loc[k, False]),
                *[pc(f.loc[k, x]) for x in ("buy", "hold", "trim", "exit")],
                pc(vols.loc[k].leader_growth / vols.loc[k].log),
            ],
        ),
    ]


def stress():
    a = ext.overview()
    b = get("concentration", "adversary", leg=0, date="trigger_age")
    t = get("summary", "miss")
    day = get("drop", "adversary", trial="own3", mode="matched")
    f = get("fractional", "adversary", mode="matched", trial="both", ratio=0.5)
    g = get("intraday", "adversary")
    s = {
        k: get("scenes", "adversary", mode=k)
        for k in ["five", "direct", "late", "joint", "joint_late"]
    }
    h = pick(read("neighbors", "adversary"), mode="matched")
    n = (
        h[h.test.ne("center")]
        .groupby("tag")
        .agg(
            n=("dd", "size"),
            gain=("gain", "min"),
            dd=("dd", "max"),
            sharpe=("sharpe", "min"),
        )
    )
    w = pick(read("age", "adversary"), mode="matched")
    u = w.groupby("tag").agg(gain=("gain", "min"), dd=("dd", "max"))
    return [
        "## 资金变体再承受相同压力",
        "5/7 后的天数表示首名观察窗，斜杠两侧为活跃及稀疏时的防守 K 比例。G/K 十日分配的 G 分别占 50% 和 25%。早期、顺序、同段配比与上表一致。这里比较的分支、买价与退出条件不因资金分配而改变。各自领涨的触发年龄占比却可能改变，因为分母按实际初始买额计。",
        named(
            ROT,
            [
                "胜率",
                "收益 / 回撤 / 夏普",
                "最大触发日 / 占比",
                "第 6 日",
                "前三占比",
                "拒买前三后收益",
                "任三日最差回撤",
                "分钟不利",
            ],
            lambda k: [
                pc(a.loc[k].win),
                st(a.loc[k]),
                f"{int(b.loc[k].most)} / {pc(b.loc[k].highest)}",
                pc(b.loc[k].age6),
                pc(a.loc[k].top3),
                pc(day.loc[k].gain),
                pc(t.loc[k].dd_max),
                pc(g.loc[k].worst_dd),
            ],
        ),
        named(
            ROT,
            ["撤代理", "五根穿价", "联合", "晚卖", "叠加", "两端半成"],
            lambda k: [
                *[
                    ratio(s[t].loc[k])
                    for t in ("direct", "five", "joint", "late", "joint_late")
                ],
                ratio(f.loc[k]),
            ],
        ),
        "下表在主估价下推迟第 1 至第 10 日各自的领涨触发，另对期限、报价、分批、配比与窗口作一次一项的邻域扰动。顺序版本各生效期内相同的参数一起移动。[资金压力](adversary/scenes.csv)和[三日错单](miss/summary.csv)。",
        named(
            ROT,
            [
                "推迟最低收益",
                "推迟最高回撤",
                "邻近数",
                "邻近最低收益",
                "邻近最大回撤",
                "邻近最低夏普",
            ],
            lambda k: [
                pc(u.loc[k].gain),
                pc(u.loc[k].dd),
                int(n.loc[k].n),
                pc(n.loc[k].gain),
                pc(n.loc[k].dd),
                num(n.loc[k].sharpe),
            ],
        ),
    ]


def transfers():
    h = pick(read("resets", "weights"), mode="matched", base="equal")
    x = {k: v.set_index("tag") for k, v in h.groupby("trial")}
    stats = get("change", "weights", mode="matched", base="equal")
    chance = get(
        "shuffle", "weights", mode="matched", base="equal", trial="within_year"
    )
    shift = get("shuffle", "weights", mode="matched", base="equal", trial="shift")
    a = read("change", "weights")
    t = a[(a["mode"] == "matched") & (a.base != "equal")]
    js = ext.gather("deals", ["P_5_25_75", "P_10_25_75"])
    w = js.pivot(index="buy", columns="tag", values="growth")
    v = w["P_10_25_75"] - w["P_5_25_75"]
    assert set(v.nlargest(2).index) == {20241121, 20250520}
    return [
        "## 调拨带来多少额外回报",
        "把每次双方都空且有新单到下一次调拨之间的交易看作一个区间。各账户在这个区间的所有买卖日不变，整户收益等于两侧各自区间收益按调拨时资金加权。可以取消一次调拨、重新结算双方盈亏，再按原未来规则调拨。比起删掉整笔交易，这样更直接地检验加仓时机。无成交也保留该次调拨。[方法](WEIGHT_PLAN.md)和[分段原表](weights/detail.zip)。",
        "表内为收益率。增加 / 减少按相对于各半的正负区间数。最高三次改回各半时只改有增益的调拨。最低三次同理只改亏损方向。最后一栏是贡献最大的调拨信号日，不一定等于当笔买入日。",
        named(
            TIMED,
            [
                "总次数",
                "增加 / 减少",
                "原资金",
                "全改各半",
                "最高一次改回",
                "最高三次改回",
                "最低三次改回",
                "最大增益日",
            ],
            lambda k: [
                int(stats.loc[k].resets),
                f"{int(stats.loc[k].benefit)} / {int(stats.loc[k].cost)}",
                *[
                    pc(x[j].loc[k].gain)
                    for j in ("actual", "control", "best1", "best3", "worst3")
                ],
                int(stats.loc[k].best),
            ],
        ),
        "### 同一策略只改信号窗口",
        "同样的 25/75 分配，五日和十日版的 60 笔买入完全相同。按个股交易归因，真爱美家（2024-11-21 买入）和会稽山（2025-05-20 买入）两笔就占十日相对五日新增对数增长的 "
        + pc(v.nlargest(2).sum() / v.sum())
        + "。按调拨区间归因会得到另一个数字，因为一次调拨可能支撑了不止一笔交易，其中还会有抵消。",
        link_table(
            [
                "方案",
                "参照",
                "调拨不同次数",
                "增加 / 减少",
                "净对数增量",
                "最大两段增量",
                "最关键调拨日",
            ],
            [
                [
                    NAMES[r.tag],
                    NAMES[r.base],
                    r.different,
                    f"{r.benefit} / {r.cost}",
                    f"{r.delta:.4f}",
                    f"{r.top2:.4f}",
                    r.best,
                ]
                for r in t.itertuples()
            ],
        ),
        "### 只打乱资金档位的日期",
        "每个自然年独立重排 4,096 次，保留各年的目标配比分布。另对全段所有非零平移逐一比较。数字为打乱后严格优于原规则的比例。年份内档位无变化时会全部打平。它只能显示历史配对的敏感性，不能校正窗口或候选的挑选。各方案使用相同种子，信号相同和市场状态持续也会使它们相关。",
        named(
            TIMED,
            [
                "年内收益更高",
                "年内回撤更低",
                "年内夏普更高",
                "平移收益更高",
                "平移夏普更高",
                "年内重排收益中位数",
            ],
            lambda k: [
                pc(chance.loc[k].gain_better),
                pc(chance.loc[k].dd_better),
                pc(chance.loc[k].sharpe_better),
                pc(shift.loc[k].gain_better),
                pc(shift.loc[k].sharpe_better),
                pc(chance.loc[k].gain_median),
            ],
        ),
        "强配比提高收益的同时往往增加波动或扩大漏单后的回撤。固定各半更适合作为观察退出效果的参照。真实账户需要独立分支历史、可核对的股数和每批余量、成交回执与双方现金核账。当前正式系统不具备上述双仓流程。",
    ]


def files():
    p = rank(ext.gather("policy", EXTRA), ["effective", "side"])
    assert set(p.tag) == set(EXTRA)
    p = labeled(p)
    p["左侧活跃份额%"] = p.middle + p["shift"]
    p["左侧稀疏份额%"] = p.middle - p["shift"]
    s = read("annual", "sleeves")
    detail = rank(
        labeled(
            s[
                "tag mode allocation year first last n w win gain cumulative dd vol sharpe".split()
            ]
        ),
        ["mode", "allocation", "year"],
    )
    return {
        "ALLOCATION.md": pack([*arms(), *separation(), *stress(), *transfers()]),
        "weights.csv": csv(p),
        "sleeves.csv": csv(detail),
    }


def separation():
    p = ext.gather("policy", ALL).sort_values(["tag", "side"])
    unique = {}
    for tag, b in p.groupby("tag"):
        unique.setdefault(tuple(b.loc[:, "arm":].to_numpy().flatten()), tag)
    assert len(unique) == 40
    v = pick(read("annual", "sleeves"), year=0, mode="matched")
    u = v[v.tag.isin(unique.values())].pivot(
        index="tag", columns="allocation", values=["gain", "dd", "sharpe"]
    )
    labels = {
        "fixed_frozen": "早期定比",
        "fixed_walk": "顺序定比",
        "all_frozen": "早期配比",
        "all_walk": "顺序配比",
        "all_seen": "同段配比",
    }
    table = []
    for key, name in labels.items():
        row = [name]
        for col in ("gain", "dd", "sharpe"):
            diff = (u[col][key] - u[col].equal) * (-1 if col == "dd" else 1)
            better = int((diff > 1e-9).sum())
            worse = int((diff < -1e-9).sum())
            row.extend(
                [
                    f"{better} / {40 - better - worse} / {worse}",
                    num(diff.median())
                    if col == "sharpe"
                    else f"{100 * diff.median():+.3f}",
                ]
            )
        table.append(row)
    v0 = pick(v, tag=Q).set_index("allocation")
    sel = pick(read("selected", "sleeves"), tag=Q)

    def desc(a):
        if a.startswith("fixed"):
            return a[5:] + "%"
        x, y, n = a.split("_")
        return n + "日 " + x[1:] + "/" + y[1:] + "%"

    def point(k):
        q = pick(sel, kind=k.split("_")[0]).set_index("window")
        return [desc(q.loc[j].label) for j in ("early", "post24", "post25")]

    return [
        "## 907 种分配方式",
        "对每对买卖规则比较固定比例 19 种，信号活跃与稀疏的目标左侧资金分别取 25% 到 75%，步长 5 个百分点，不同搭配 × 8 个窗口共 880 种。另有逆波动、逆下行、最小方差、相对动量各两种历史长度。窗口从 T−1 向前数，有任一首名即活跃。过去收益可使用截至 T 的已知净值，未满 121 日各半。两侧收盘均空且至少一侧有计划才允许重新分配。详细见[约定](SLEEVES_PLAN.md)。",
        "46 条标签按完整左右两侧的买卖参数去重为 40 对。每个指标按优于 / 持平 / 差于各半排列，中位差均以正为改善。收益和回撤用百分点。相同标签会共享信号和持仓，40 对也不独立。各半是两侧买卖规则完全相同条件下的各半对照。",
        link_table(
            ["选比口径", "收益", "中位改善", "回撤", "中位改善", "夏普", "中位改善"],
            table,
        ),
        "早期只用 2017–2022 年选一次。顺序版在 2025 年初和 2026 年初另按此前可见的注册制后资料重选。定比仅允许固定比例，配比允许固定、动态切换及历史风险。训练期五项情景中考查各半之上的分数，另对相邻窗口及比例平滑。同段配比使用整段已知成绩选出，供估计选择偏差。所有策略的交易历史都跨年。同一段中选出的权重仅在下一段的收盘计划上生效。详见[所选比例](sleeves/selected.csv)。各方案分配的[逐年原值](sleeves.csv)使用小数。追加 45 个代表的[双侧参数](weights.csv)含生效日。",
        "### 双 K 5/7 原报价",
        "左侧为防守 K，右侧为防守 K15W。双值先活跃后稀疏。2023 年 4 月至 2024 年末、2025 年和 2026 年三个生效时段按原信号日期分配，晨间不改昨晚计划。早期版一直沿用第一栏，同段版的规则详见[资金参数](funds/policy.csv)。",
        link_table(
            ["选择空间", "首期", "2025", "2026"],
            [["仅固定", *point("fixed")], ["允许切换", *point("all")]],
        ),
        link_table(
            ["变体", "胜率", "累计收益", "最大回撤", "年化波动", "夏普"],
            [
                [
                    what,
                    pc(v0.loc[k].win),
                    pc(v0.loc[k].gain),
                    pc(v0.loc[k].dd),
                    pc(v0.loc[k].vol),
                    num(v0.loc[k].sharpe),
                ]
                for k, what in {
                    "equal": "各半",
                    "drift": "初始各半不再调拨",
                    **labels,
                }.items()
            ],
        ),
        "顺序配比只在选择资金时遵守上述学习边界。5/7 及两个退出条件来自更早的同段发现，不得把整个模型说成历史未知。故障情景仍按模拟运行中原参考账的时间规则重选，不向历史回填该场景中发生的漏单。",
    ]
