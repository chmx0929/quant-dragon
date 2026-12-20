"""两份独立收盘义务、局部配对和顺序反证表，逐项从归档合成。"""

import pandas as pd

from . import finalbook as fb
from . import publication as pub
from .materials import KK, get, named, num, pack, pick, ratio, read, st
from .publication import begin, link_table, pc

CENTERS = tuple(k for k in pub.JOINT if "_part" in k or k.endswith(("either", "both")))
PROBES = (
    "J_KK_part0",
    "J_KK_part50",
    "J_KK_part75",
    "J_KK_part100",
    "J_KK_either",
    "J_KK_split_family",
    "J_KK_split_risk",
    "J_GK_part0",
    "J_GK_part50",
    "J_GK_part100",
    "J_GK_split_family",
)
LEVEL = {-1: "任一", -2: "同晚", **{v: f"{v}%" for v in (0, 25, 50, 75, 100)}}
WEIGHTS = ("35/35", "50/50", "65/65", "25/75", "35/65", "50/75 十日")


def table():
    q = fb.overview()
    parts = read("orders", "joint")

    def row(tag):
        r = q.loc[tag]
        side = int("_KK_" in tag)
        p = pick(parts, tag=tag, leg=0, action="sell", wallet=side)
        p = p[p.px > 0]
        days = p.groupby("signal").day.nunique()
        return [
            f"{int(r.w)}/{int(r.n)}",
            pc(r.win),
            st(r),
            pc(r.trigger6),
            pc(r.sale6),
            pc(r.top1),
            pc(r.top3),
            f"{int((days > 1).sum())}/{len(days)}",
        ]

    assert len(CENTERS) == 14
    return named(
        CENTERS,
        [
            "胜/平",
            "胜率",
            "收益 / 回撤 / 夏普",
            "第 6 日触发",
            "第 6 日卖出",
            "最大一笔贡献",
            "前三贡献",
            "慢侧分日 / 领涨",
        ],
        row,
    )


def actual():
    sales = read("orders", "joint").query(
        "leg==0 and action=='sell' and px>0 and tag.str.endswith('_part50')",
        engine="python",
    )
    result = []
    for tag, p in sales.groupby("tag", sort=False):
        slow = p[p.wallet.eq(int("_KK_" in tag))]
        names = read("deals", "joint").query("tag==@tag").set_index("signal")
        x = slow.pivot(
            index="signal", columns="part", values=["day", "decided", "why", "px"]
        )
        assert not x.isna().any().any() and len(x) == len(slow) // 2
        for day, r in x.iterrows():
            trade = names.loc[day]
            a, b = r["day"][0], r["day"][2]
            result.append(
                [
                    tag,
                    day,
                    trade.symbol,
                    trade["name"],
                    trade.buy,
                    *[r[k][s] for s in (0, 2) for k in ("decided", "why", "day", "px")],
                    "同日" if a == b else "信号份先卖" if a < b else "转弱份先卖",
                    trade.sell,
                    100 * trade.ret,
                ]
            )
    z = pd.DataFrame(
        result,
        columns="标识 信号日 证券 简称 买入日 信号份决定 原因一 信号份卖日 成交分一 转弱份决定 原因二 转弱份卖日 成交分二 先后 整股清仓日 整股合并收益率%".split(),
    )
    v = z[z.标识.eq("J_KK_part50")]
    assert v.先后.value_counts().to_dict() == {
        "同日": 12,
        "信号份先卖": 6,
        "转弱份先卖": 5,
    }
    return pub.csv(z)


def local():
    s = read("surface", "joint")
    assert len(s) == 18144 and s.id.nunique() == 16128
    rows = []
    for family, v in s.groupby("family", sort=False):
        a = v.pivot(
            index=["fast", "slow", "watch", "lookback", "quote", "weight"],
            columns="split",
            values=["gain", "win", "dd", "sharpe", "top3", "joint_late_dd"],
        )
        assert len(a) == 1296 and not a.isna().values.any()
        for k in (25, 50, 75, 100, -1, -2):
            change = a.xs(k, axis=1, level=1) - a.xs(0, axis=1, level=1)
            wins = change.mul([1, 1, -1, 1, -1, -1], axis=1).gt(1e-9).sum()
            rows.append(
                [
                    family,
                    LEVEL[k],
                    *wins.tolist(),
                    f"{100 * change.gain.median():+.2f}",
                    f"{change.sharpe.median():+.3f}",
                ]
            )
    return link_table(
        [
            "族",
            "信号份额",
            "收益高",
            "胜率高",
            "回撤小",
            "夏普高",
            "前三低",
            "叠加回撤小",
            "收益差中位点数",
            "夏普差中位",
        ],
        rows,
    )


def peaks():
    p = read("picks", "joint").set_index("tag")

    def row(tag):
        r = p.loc[tag]
        return [
            f"{r.fast}/{r.slow}",
            f"{r.watch}/{r.lookback}",
            LEVEL[r.split],
            int(r.quote),
            WEIGHTS[r.weight],
            pc(r.win),
            st(r),
            pc(r.top3),
            pc(r.joint_late_dd),
        ]

    return named(
        p.index,
        [
            "快慢上限",
            "起看/回看",
            "信号份额",
            "报价",
            "快侧活跃/稀疏",
            "胜率",
            "收益 / 回撤 / 夏普",
            "前三",
            "叠加回撤",
        ],
        row,
    )


def pressure():
    source = "jointcheck"
    test = {
        m: get("scenes", source, mode=m)
        for m in ("direct", "joint", "late", "joint_late")
    }
    result = get("fractional", source, mode="matched", trial="both", ratio=0.5)
    drop = get("drop", source, mode="matched", trial="own3")
    all3 = get("triple_summary", source)
    stress = get(
        "source", source, mode="fiveKnown", scope="wide", source="none", year=0
    )

    def row(k):
        return [
            *[ratio(z.loc[k]) for z in test.values()],
            ratio(result.loc[k]),
            ratio(drop.loc[k]),
            pc(all3.loc[k].dd_max),
            ratio(stress.loc[k]),
        ]

    return named(
        PROBES,
        [
            "撤代理",
            "联合",
            "晚卖",
            "叠加",
            "各半成交",
            "去各自前三",
            "三天缺席最深回撤",
            "去开盘叠加宽拦",
        ],
        row,
    )


def timing():
    intraday = get("intraday", "jointcheck")
    high = get("concentration", "jointcheck", leg=0, date="trigger_age")
    bad = get("age", "jointcheck", age=6, mode="matched")
    tranches = [
        get("tranches", "jointcheck", mode=k) for k in ("early_slice", "residual")
    ]
    starts = get("cold", "joint", mode="matched", period="year", ref=KK)
    tail = get("tail", "rollcheck")

    def row(k):
        x = starts.loc[k]
        m = high.loc[k]
        return [
            f"{int(m.most)} / {pc(m.highest)}",
            pc(intraday.loc[k].worst_dd),
            ratio(bad.loc[k]),
            *[ratio(g.loc[k]) for g in tranches],
            f"{x.gain_ok} / {x.dd_ok} / {x.sharpe_ok}",
            st(tail.loc[k]),
        ]

    return named(
        PROBES,
        [
            "最高触发日/占比",
            "分钟逆序回撤",
            "第六日触发推迟",
            "首份首日失效",
            "余份首日失效",
            "33 次收益/回撤/夏普占优次数",
            "连账 2025 起收益 / 回撤 / 夏普",
        ],
        row,
    )


def confidence():
    a = get("relative", "jointcheck", base=KK, mode="matched", block=3)
    b = get("correction", "control", base=KK, metric="sr")
    z = fb.gather("annual", PROBES)
    annual = {
        start: pick(z, origin=start, mode="matched", year=0).set_index("tag")
        for start in (20110101, 20200101, 20250116)
    }

    def row(k):
        u = a.loc[k]
        r = b.loc[k]
        return [
            *[ratio(y.loc[k]) for y in annual.values()],
            pc(u.gain_up),
            pc(u.sharpe_up),
            f"{num(u.sharpe_p025)} 至 {num(u.sharpe_p975)}",
            f"{r.solo:.4f} / {r.corrected:.4f}",
        ]

    return named(
        PROBES,
        [
            "2011–2016",
            "2020 起",
            "2025-01-16 起",
            "收益较高",
            "夏普较高",
            "夏普差中间 95%",
            "单项 / 校正尾比",
        ],
        row,
    )


def sequence():
    s = read("selected", "roll")
    assert len(s) == 18 and s.fallback.sum() == 0
    rows = []
    for r in s.itertuples():
        rows.append(
            [
                r.family,
                r.kind,
                r.last,
                r.applies,
                r.choices,
                f"{r.fast}/{r.slow}",
                f"{r.watch}/{r.lookback}",
                LEVEL[r.split],
                r.quote,
                WEIGHTS[r.weight],
            ]
        )
    return link_table(
        [
            "族",
            "重选",
            "截至",
            "生效门槛",
            "合格数",
            "上限",
            "起看/回看",
            "信号份额",
            "报价",
            "快侧资金",
        ],
        rows,
    )


def history():
    y = fb.overview()
    tail = get("tail", "rollcheck")
    joint = get("scenes", "rollcheck", mode="joint")
    late = get("scenes", "rollcheck", mode="joint_late")
    omit = get("drop", "rollcheck", mode="matched", trial="own3")

    def row(k):
        r = y.loc[k]
        return [
            pc(r.win),
            st(r),
            pc(r.trigger6),
            pc(r.top3),
            ratio(joint.loc[k]),
            ratio(late.loc[k]),
            ratio(omit.loc[k]),
            st(tail.loc[k]),
        ]

    return named(
        pub.ROLLED,
        [
            "胜率",
            "收益 / 回撤 / 夏普",
            "第六日触发",
            "前三",
            "联合",
            "叠加",
            "各去前三",
            "连账 2025 起收益 / 回撤 / 夏普",
        ],
        row,
    )


def files():
    return {
        "exit_parts.csv": actual(),
        "JOINT.md": pack(
            [
                begin("两种收盘条件各管一份，能否降低依赖"),
                "双 K 5/7 的整笔转弱版保留为简化参考，慢侧各半只作风险对照。两者在主段的差距小于成交口径造成的变动。新信号分批能在部分延卖情景少损失，无法保证遇到连跌就卖得掉。以下除单独标明外，均为 2023-04-10 至 2026-12-04 主估价复合收益与日终回撤。交易成本、容量、整手及本金假定见[验证限制](../../docs/A21337_VALIDATION.md)。",
                "## 同一笔如何拆",
                "在[原始报价和资金约束](METHOD.md)上，两侧本金各半。双 K 的防守 K、G/K 的防守 K 都用快侧 5 日上限，从第 2 日起累计绝对波动达到信号日十日平均真实波幅时全部触发。双 K 的 K15W 或 G/K 的 G 用慢侧 7 日上限。只对领涨这样处理，突破仍按该侧原表。快侧先卖完后可以按规则另买，慢侧没清完就不能另开。",
                "中央组从第 4 日收盘起，若当晚出现两门的并集首名，且持仓复权收盘低于买入复权成本与历次复权收盘的最高值，触发信号份。从第 5 日收盘起，复权收盘不高于 3 个交易日前时触发转弱份。两份互相独立，各只触发一次。第 7 日收盘触发所有尚未触发的份额。所有决定最早次日执行，触发当晚平静时各自按原规则提价，过期恢复卖出下限。整股全部清仓以后才计算该笔输赢。",
                "0% 全用转弱，100% 全用信号。25% 等比例指慢侧原股数分给新信号的份额，剩余按转弱。任一触发指任一条件达标便整笔退出。同晚两项触发须同一次收盘均满足，仍受寿命上限约束。最大一笔贡献指全段贡献最大的一笔占组合累计对数收益的比例。分日列按慢侧已清仓领涨计算。",
                table(),
                "双 K 慢侧各半的 23 笔中，12 笔两份在同一天卖，6 笔信号份先卖，5 笔转弱份先卖。例如 2024-03-20 的信号，转弱份在 28 日卖出，另一份在 4 月 1 日卖出。[逐份决定、卖价与清仓](exit_parts.csv)。标记 expiry 是到期，drift 是转弱，opportunity_fade 是新信号且回落。两份都可能以到期方式触发。",
                "首次核对分份拒单时发现，曾按固定批次编号识别早卖与余仓，转弱份先触发时会错分。在生成[jointcheck 反证](jointcheck/manifest.json)前已改为按实际应卖日和当日开盘前剩余义务判断。同日两份触发时不会把其中一份算成更早指令。[成交核](engine.py)与[逐股账](audit.py)已核对。该错误发生在模拟拒单的分类中。正式单仓不涉及两份卖单。",
                "## 让买价、期限、配比相同，单独改分批",
                "每族 1,296 个背景，分别与同背景转弱整笔相比。下表只数严格改善。参数及其交易日高度重合，这些数不能拿来做 1,296 次独立试验的显著性检验。收益差单位为百分点。",
                local(),
                "新信号各半对双 K 夏普的中位改善只有约 0.013，G/K 的中位数为负。缩小主段回撤与降低前三笔集中度没有同步发生。只看某一组最好结果容易高估分批作用。",
                "## 资金和成交反证",
                "表中双数是收益 / 最大回撤。联合把开盘代理移除、加严分钟证据并对开盘价作不利一分处理。叠加再让首个应卖日不执行。各半成交指买卖首个可成交日各只成交一半，买余取消、未卖继续占仓。去前三按各自原路径挑出三笔正对数贡献最大的真实买日，双方全部拒买再模拟。全体三日失联穷举 392,084 种日期组合，表中报其最差回撤。最后一列额外撤掉全部开盘优价，在有证据时要求五根穿价，15 个历史标题宽拦一并生效，不能视作真实公告确认。",
                pressure(),
                "最高触发日按已平仓领涨的初始金额占昨净值归一，分批按股数拆分。第六日推迟只改第 6 日收盘触发的全部领涨卖单。首份或余份失效只跳过对应的第一应卖日，已成交份额不会被卖第二次。启动比较为相同起点与双 K 四日比较的 33 个各 242 日窗口，存在重叠。2025 起沿用 2024 年底历史和现金。",
                timing(),
                "## 换起点与不确定性",
                "前三列是不同起点重新空仓启动的收益 / 回撤。其后与双 K 四日按三个月共同成块、循环抽样 10,000 次。末列用 15 个季度同步换号的标准化收益差。详见[口径与限制](EVIDENCE.md)。",
                confidence(),
                "## 在局部网格中回看选择",
                "局部交叉共 18,144 个位置，对应 16,128 套不同参数。快侧 4、5、7，慢侧 7、8、9，排除相同上限。信号从第 3、4、5 日开始，转弱最早为后一天和回看天数加一的较大值，回看 2、3、4 日。报价 0 为原参数，1 把防守 K 的领涨买价折让改为 60 个基点，突破折让改为 0、回落改为 4%。2 改成领涨折让 60 个基点、突破折让 50 个基点、突破 5 天或回落 1%、提价 25 个基点。所有报价沿用严格低于。资金为快侧活跃 / 稀疏时的本金百分比，除注明十日外用前 4 日。",
                "综合看同族六个情景相对原价 5/7 各半转弱的分数，均值 50%、最弱 30%、主估价 20%。全组可选整笔，分批只选两份。跨族先对两族和六档资金平均，优先高均值，次看最弱，实际使用各半。详见[约定](JOINT_PLAN.md)、[快慢侧参数](joint/policy.csv)和[入围来源](joint/picks.csv)。重复入选保留原位置。这一节都是回看值。",
                peaks(),
                "## 三个训练截止点能否事前选中",
                "每轮截断后，用主估价、撤代理、五根、联合、晚卖、各自拒买前三笔重算。早期的联合项依照[缺证例外](GRID_PLAN.md)。全选 all 每族 9,072 项，中央七选 seven 限定原报价与各半资金，只切换本页 7 种慢侧退出，共用分批 shared 在 648 个候选中跨两族与六档资金比较。每一轮只对生效后首次合格的新信号应用，持仓、历史和已挂单延续。见[训练约定](ROLL_PLAN.md)、[实际入选](roll/selected.csv)、[交易日切换记录](roll/switches.csv)。",
                sequence(),
                "两族在 2017–2022 训练的中央组都选择信号份 25%，之后两次都选 0%。这意味着 2025 年和 2026 年的中央组持有期规则与整笔转弱相同。固定各半并没有连续被历史训练选中。2025 起为继承旧仓的后段，不能和上表单独开账混用。",
                history(),
                "双 K 中央七选比全选简洁，历史收益也更高，但与原价各半转弱只差不到 1 个百分点。买卖逻辑与试验范围此前已看过整段行情，限制时间顺序只能排除直接调用未来成交，不能消除本次设计中的样本选择。",
            ]
        ),
    }
