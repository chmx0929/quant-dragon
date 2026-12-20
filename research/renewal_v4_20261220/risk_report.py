"""成交、漏单和风险口径表。所有复利由对应情景自身的未来现金与持仓重走。"""

from __future__ import annotations

from .tables import (
    CORE,
    LIMIT,
    MAIN,
    PERIODS,
    data,
    frame,
    join,
    label,
    number,
    pct,
    table,
)


def sizing(sample):
    z = frame(data("performance", "summary").query("sample==@sample"))
    y = data("performance", "risk").query("sample==@sample")
    post = frame(y.query("risk=='same15'"))
    live = frame(y.query("risk=='15_242'"))
    rows = []
    for k in CORE:
        s = z.loc[k]
        r = live.loc[k]
        rows.append(
            [
                label(k),
                pct(s.mean_gross),
                pct(s.vol),
                number(s.sharpe),
                number(s.calmar),
                pct(post.loc[k].gain, True),
                pct(r.gain, True),
                pct(r.dd),
                pct(r.vol),
            ]
        )
    return table(
        [
            "方案",
            "平均仓位",
            "年化波动",
            "夏普",
            "卡玛",
            "同波动收益",
            "滚动留现收益",
            "留现回撤",
            "留现波动",
        ],
        rows,
    )


def proof(sample):
    q = frame(data("execution", "proof").query("sample==@sample"))
    rows = []
    for k in CORE:
        v = q.loc[k]
        rows.append(
            [
                label(k),
                f"{v.all_direct}/{v.partly_direct}/{v.zero_direct}",
                f"{v.auction}/{v.tickets}",
                v.thin,
                v.denied_sales,
                v.incompatible,
                pct(v.dd),
                pct(v.minute),
                pct(v.adverse),
            ]
        )
    return table(
        [
            "方案",
            "买入全竞价/混合/全盘中",
            "竞价单/成交单",
            "薄穿价",
            "卖单未成",
            "首根不合",
            "收盘回撤",
            "分钟回撤",
            "不利顺序",
        ],
        rows,
    )


SCENES = {
    "matched": "严格估价",
    "strictOpen": "只认直接竞价",
    "legacy": "原估价",
    "first_minute": "首根分钟边界",
    "tick": "报价作不利一分",
    "onecent": "穿价加深一分",
    "floor": "跌停开盘不卖",
    "fiveKnown": "盘中至少五根",
    "middle5": "剔除头尾再要五根",
    "late": "卖出延迟一天",
    "joint_late": "联合延卖",
    "hard": "全撤开盘改善并要五根",
    "hard_late": "全撤并延卖",
    "half_buy": "半量买入",
    "half_sell": "首卖半量",
    "fill_50": "买卖各半",
    "headlines": "公告标题全部拦截",
    "headlines_joint_late": "标题拦截及联合延卖",
}


def scenes(b):
    d = data("pressure", "scenes").query("start==@b")
    who = ["v4", "J", "L35", "L45_U", "M40", "M45", "P45", "GH40", "GH45"]
    rows = []
    for key, name in SCENES.items():
        v = d[d.scenario == key]
        if not len(v):
            continue
        f = frame(v, who)
        rows.append(
            [name]
            + [
                pct(f.loc[k].gain, True) + ("*" if f.loc[k].still_held else "")
                for k in who
            ]
        )
    g = d[
        d.scenario.isin(
            [
                "matched",
                "late",
                "joint_late",
                "hard",
                "strictOpen",
                "headlines_joint_late",
            ]
        )
    ]
    more = []
    for scen, v in g.groupby("scenario", sort=False):
        for k in ["L45_U", "GH40", "GH45"]:
            x = v[v.tag == k].iloc[0]
            more.append(
                [
                    SCENES[scen],
                    k,
                    int(x.n),
                    pct(x.win),
                    pct(x.gain, True),
                    pct(x.dd),
                    number(x.sharpe),
                    int(x.still_held),
                ]
            )
    return join(
        [
            table(["情景收益"] + list(map(label, who)), rows),
            table(
                [
                    "关键情景",
                    "方案",
                    "平仓",
                    "胜率",
                    "累计收益",
                    "回撤",
                    "夏普",
                    "期末仍持",
                ],
                more,
                left=2,
            ),
        ]
    ).strip()


def missed(b):
    all_d = data("omission", "summary").query("start==@b")
    g = data("omission", "relative").query("start==@b and baseline=='L45_U'")
    rows = []
    for k in CORE:
        for n in (1, 2, 3):
            x = all_d[(all_d.tag == k) & (all_d.degree == n)].iloc[0]
            z = g[(g.tag == k) & (g.degree == n)]
            extra = (
                ["—", "—"]
                if len(z) == 0
                else [pct(z.iloc[0].above), pct(z.iloc[0].changed_above)]
            )
            rows.append(
                [
                    label(k),
                    n,
                    int(x.changed),
                    pct(x.low, True),
                    pct(x.q05, True),
                    pct(x.maxdd),
                    *extra,
                ]
            )
    return table(
        [
            "方案",
            "漏买日",
            "改变收益的组合",
            "最低收益",
            "收益第 5 分位",
            "最坏回撤",
            "高于 L45_U",
            "至少一方变动后高于",
        ],
        rows,
    )


def misses(b):
    f = data("omission", "relative").query("start==@b and baseline=='L45_U'")
    rows = []
    for v in (
        f[f.tag.isin(["GH40", "GH45", "M40", "M45", "P45"])]
        .sort_values(["degree", "tag"])
        .itertuples()
    ):
        rows.append(
            [
                v.tag,
                v.degree,
                str(v.at),
                pct(v.own, True),
                pct(v.ref, True),
                f"{100 * v.min_gap:+.2f}",
                pct(v.above_sr),
                pct(v.below_dd),
            ]
        )
    return table(
        [
            "方案",
            "个数",
            "最小收益差的买入日",
            "本方案",
            "L45_U",
            "相差百分点",
            "夏普较高占比",
            "回撤较小占比",
        ],
        rows,
    )


def cycles(b):
    x = data("omission", "groups")
    x = x[x.start == b]
    rows = []
    for k in CORE:
        subset = x[x.tag == k]
        row = [label(k)]
        for n in ("top1", "top2", "top3", "top5", "cycles1", "cycles2", "cycles3"):
            r = subset[(subset.source == k) & (subset.type == n)]
            assert len(r) == 1
            row.append(pct(r.gain.item(), True))
        rows.append(row)
    return table(
        ["方案", "前一笔", "前二笔", "前三笔", "前五笔", "前一轮", "前二轮", "前三轮"],
        rows,
    )


def outages(b):
    f = data("failure", "outages")
    x = f[(f.start == b) & f.both & (f.prob == 10)]
    rows = []
    for k in MAIN:
        v = x[x.tag == k].iloc[0]
        rows.append(
            [
                label(k),
                pct(v.low, True),
                pct(v.gain, True),
                pct(v.win),
                pct(v.dd),
                pct(v.dd95),
                pct(v.above),
            ]
        )
    return table(
        [
            "方案",
            "收益第 5 分位",
            "收益中位",
            "胜率中位",
            "回撤中位",
            "回撤第 95 分位",
            "高于 L45_U 占比",
        ],
        rows,
    )


def report():
    parts = [
        "# 实际成交、资金风险和错过机会",
        LIMIT,
        "入口包括[年度对照](ANNUAL.md)、[逐单证据](orders.csv)、[逐笔汇总](trades.csv)、[续期归因](DEPENDENCE.md)和[全部压力情景](pressure.csv)。按当时委托价格和可用现金逐日运行。盘后估价与真实交易回报之间仍有距离。",
        "## 单位风险和实际风险",
        "平均仓位是收盘股票市值占净值的交易日平均数。夏普用全体日收益均值除以样本标准差再乘 √242，计空仓日，无风险利率取零。卡玛为年复合收益率除以收盘最大回撤。相同波动列事后用 15% 除以全段波动给每日收益缩放，只供横向比较，不能作为开仓比例。另一列在收盘空仓时根据过去 242 日模拟组合收益估计波动，为下段交易留出现金，目标 15%，不加杠杆，另有逐日算法交叉验算。该版本没有按实际波动精确对齐。",
    ]
    for sample, b, title in PERIODS[::-1]:
        parts.extend(["### " + title, sizing(sample)])
    parts.extend(
        [
            "注册制后 GH45 原始收益高于 GH40，但其波动更大，按 15% 同风险换算后两者次序反转。慢侧分批 J 在近期的夏普接近很多高收益方案，平均实际持仓较低。不能把年化夏普直接外推到未来。",
            "## 成交证据与盘中回撤",
            "近期只有原开盘标志有效、竞价价量为正、价格与开盘差不超过 0.0051 元，且金额除以成交量与竞价价差不超过 0.011 元和竞价价 0.1% 两者较大值时，才保留原开盘穿价改善。2025 年 1 月 16 日前撤去开盘改善。其他成交按限价估计，无有效开盘支持时买价至多为当日最高价，卖价至少为当日最低价。这是保守估价约定，不能证明实际队列、成交量或成交时点。成交证据不参与前晚选股。",
            "买入按同日同股合并，混合指两侧证据不同。右侧的单数按账户侧及卖出份额分开计，包括买卖。薄穿价为非直接竞价成交且严格穿价不足五根分钟的委托。首根不合指首个穿价分钟的高低范围未覆盖当日估价，盘中重放改从最早覆盖估价的分钟计。分钟回撤按持仓各分钟收盘路径，另列分钟内价格先有利再不利的压力值，双方均按分钟序列更新现金与市值。日内最大回撤和单日收盘跌幅是不同指标。",
        ]
    )
    for sample, b, title in PERIODS[::-1]:
        parts.extend(["### " + title, proof(sample)])
    parts.extend(
        [
            "近期 GH 两组同为 24 笔完整买入，17 笔两侧已成交部分都有竞价支持，7 笔靠盘中穿价。合计 107 张成交单中 76 张有竞价支持，31 张靠盘中，另有一张卖单当天未成交。注册制后两组各有 55 张首根分钟与估价不相容，都在直接竞价资料期之前。不能将 887 天的全部收益看作同样可靠。",
            "最大赢家 601579.SH 在 2025 年 5 月 20 日，两侧买限均为 15.97 元，只有 09:31 至 09:36 六根分钟严格低于买限。5 月 28 日快侧按 25.81 元竞价估值，29 日慢侧两个份额同日报价 25.88 元，按盘中穿价估值。GH45 这次买款占前收净值 60.86%，个股合并回报约 62.03%。若把早盘前五分钟去掉后还要求五根穿价，买不到该笔。原始分钟证据在[全部盘中买入的穿价时刻](results/independent/crossings.csv)，价格为分。",
            "## 变更成交假设",
            "星号表示期末仍有未卖仓位，收益按收盘盯市。只认直接竞价要求所有买卖均以获支持且严格穿价的开盘成交，其他机会作废或排队。原估价恢复前期代理。首根分钟边界为早期无直接竞价但开盘穿价时，用第一根分钟区间内对己方较差的价格并受限价约束。穿价加深要求比原规则再穿一分，报价不利一分是已获改善的价格向不利方向移一分。",
            "盘中五根要求未获得开盘改善时有五根分钟严格穿价。剔除头尾采用 09:35 之后到 14:56。联合延卖把有支持的开盘改善减一分，其他要求五根，还把卖单延至原应卖日之后一个交易日。全撤要求任何成交都放弃开盘改善并有至少五根穿价。卖单未成交时保持待卖，原报价时钟照走。半量卖出只限第一次可成交时，余量保留。",
            "公告标题拦截把调查、待核实或解禁相关标题全部当作拒买。注册制后 134 个信号中涉及 15 个，近期 9 个。封存资料未确认这 15 个都应剔除，标题也不能替代当时实际可读的公告原件和主体判断。此项仅衡量误报或资料缺失的代价。",
        ]
    )
    for _, b, title in PERIODS[::-1]:
        parts.extend(["### " + title, scenes(b)])
    parts.extend(
        [
            "近期 GH45 绝对收益在多数条件下领先。撤掉全部竞价改善并核五根时低于 L45_U，联合延卖时也低于 M45。注册制后联合延卖的结果同样削弱 GH 的相对优势。撮合条件会改变成交名单、持有期限和后续现金，严苛条件下收益也可能意外上升。",
            "## 同日拒买并重走后续机会",
            "同时拒绝当天两侧的全部新买，不阻拦原卖单。注册制后 134 个可下单日，单、双、三日分别 134、8,911、392,084 种。近期 66、2,145、45,760 种。分母包括当日原本就不买的情况。另报剔除双方均未变化后的比例。以下百分比衡量给定历史的情景覆盖，不能解释为实盘跑赢概率。最小收益和最大回撤可以来自不同日组。",
        ]
    )
    for _, b, title in PERIODS[::-1]:
        parts += ["### " + title, missed(b), misses(b)]
    parts += [
        "最初严格估价下，近期 GH40 与 GH45 在全部双漏买中均领先 L45_U。改按首根穿价分钟重估后 GH40 会有 15 组落后，见下文。三次共同漏买可使 GH40 落后，GH45 最小差仅约 0.27 个百分点。更长窗口里只漏两笔就能反转 GH45 与 L45_U 的相对次序。共同比较也不能掩盖绝对跌幅。",
        "2023 年 8 月 29 日若 GH45 没买到 601001.SH，会错过一笔约 +19.16% 的股票，次日还会新增原本没买的 000006.SZ，个股约 −17.91%。以后本侧近十二笔历史也改变。全段最大收盘回撤因此从 6.80% 升至 18.02%。近期单漏买最差回撤出现在 2026 年 1 月 20 日的 600955.SH。",
        "## 每个方案剔除自己的强项",
        "按原路径的账户对数增长贡献从高到低，拒买其前若干笔，后续资金和买卖重算。持仓日期有交集的交易连成一轮，按轮合计贡献排序，整轮期间所有新入场都拒买。这一表各方案被拒的日期不同，只用于衡量集中度。",
    ]
    for _, b, title in PERIODS[::-1]:
        parts += ["### " + title, cycles(b)]
    parts += [
        "## 随机交易中断",
        "每个交易日独立以 10% 的假设概率同时让买单落空、卖单当日未成交。所有账户共用 4,096 套中断日期，未成交的卖单继续重报。这个假设用于衡量脆弱性，实际故障频率和成簇程度未知。另有 5% 和 20%、仅拒买和中断后的暂停开仓，见[基准结果](results/failure/)及[追加组合结果](results/incidents/)。",
    ]
    for _, b, title in PERIODS[::-1]:
        parts += ["### " + title, outages(b)]
    parts.append(boundaries())
    return join(parts)


def boundaries():
    from .storage import get

    x = get("bounds", "summary")
    z = get("repriced", "missing")
    blocks = get("repriced", "blocks")
    parts = [
        "## 对照组在缺少开盘证明时会被低估多少",
        "严格估价在缺开盘证明时使用当日不利价格边界。若常驻委托在首根穿价分钟就能成交，这个保守估价可能超出那一分钟的范围。2025-09-23 的 001389.SZ 在 L35 与 L45_U 卖单上格外明显。卖限 76.61 元，当日开盘 87.50 元缺少直接支持，严格估 80 元，首根穿价分钟为 87 至 88 元，到 13:01 的分钟才首次容纳 80 元。",
        "增加一组对所有账户一致的撮合。继续保留有证据的真实竞价行情。其他买单取买限和首根严格穿价分钟最高价的较低者，卖单取卖限和首根穿价分钟最低价的较高者。另作两个检查，按该分钟开盘与限价间可行值计价，或延卖一个交易日。日内估价不会进入当天开盘前决定。延卖若无原始分钟不假成交，此处只有三个时间重选账户 2024-03-12 的 603215.SH 出现缺口。这些估价同样不能证明排队成交。",
        "表中均为累计收益。只改后段在 2025-01-16 起才改估价，整段首根则对所有未获竞价改善的订单都用首根边界。后两列分别换用分钟开盘边界、首根边界加卖单延迟。重算买入成本、后续持仓、现金及胜负。[逐年对照](ANNUAL.md)与[逐笔估价变化](results/bounds/)均有保留。",
    ]
    for _, b, title in PERIODS[::-1]:
        y = x[x.start == b].pivot(index="tag", columns="bound", values="gain")
        rows = [
            [label(k)]
            + [
                pct(y.loc[k, r], True)
                for r in ("same", "post", "all", "bar_open", "bound_late")
            ]
            for k in CORE
        ]
        parts.append("### " + title + "按首根穿价重估")
        parts.append(
            table(
                ["方案", "严格估价", "只改后段", "整段首根", "分钟开盘", "首根并延卖"],
                rows,
            )
        )
        v = z[(z.start == b) & (z.bound == "all")].copy()
        rows = []
        for k in ("GH40", "GH45", "M40", "M45", "P45"):
            d = v[v.tag == k].sort_values("degree")
            w = blocks[
                (blocks.start == b)
                & (blocks.bound == "all")
                & (blocks.block == 20)
                & (blocks.tag == k)
            ].iloc[0]
            rows.append(
                [k]
                + [f"{s.behind}/{s.cases}" for s in d.itertuples()]
                + [f"{v0 * 100:+.2f}" for v0 in d.low_gap]
                + [f"[{w.low:+.3f}, {w.high:+.3f}]"]
            )
        parts.append(
            "分别漏买一至三天后，低于同样故障的 L45_U 的组合数与最小收益差。差值为百分点，配对区间为无故障账户按 20 天时间块同步重抽的对数增长差。"
        )
        parts.append(
            table(
                [
                    "方案",
                    "单漏落后",
                    "双漏落后",
                    "三漏落后",
                    "单漏最小差",
                    "双漏最小差",
                    "三漏最小差",
                    "对数差区间",
                ],
                rows,
            )
        )
    return join(parts).strip()
