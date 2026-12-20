"""集中展示研究偏差、日序选择和同风险差异的核验结果。"""

from __future__ import annotations

from .storage import get
from .tables import LIMIT, PERIODS, data, join, number, pct, result, table

REP = ["GH40", "GH45", "M40", "M45", "P45", "N45", "Peak"]


def search():
    rows = []
    for k, title in (
        ("duration", "强弱及持有期限"),
        ("broad", "广域取样"),
        ("components", "分项交叉"),
        ("combine", "跨项组合"),
    ):
        p = get(k, "summary").iloc[0]
        t = get(k, "settings")
        rows.append(
            [
                f"[{title}]({k}.py)",
                f"{p['count']:,}",
                f"{p.moments:,}",
                pct(t.reg_gain.max(), True),
                pct(t.auc_gain.max(), True),
                f"{t.score.max():.4f}",
            ]
        )
    return table(
        ["阶段", "位置", "双窗统计指纹", "注册制后高值", "近期高值", "基础分高值"], rows
    )


def chronological(b, sample):
    u = get("training", "summary")
    v = get("quarter", "summary")
    z = get("calendar", "summary")
    rows = []
    labels = {"mean": "各项均值", "raw": "原分最高", "pressure": "压力最高"}
    for prefix, name in [("F_", "2022 后固定"), ("T_", "按期重选"), ("Q_", "季度重选")]:
        for k, h in labels.items():
            d = v[v.start == b] if prefix == "Q_" else u[u["sample"] == sample]
            f = d[d.tag == prefix + k].set_index("mode")
            rows.append(
                [
                    name,
                    h,
                    result(f.loc["matched"], False),
                    number(f.loc["matched"].sharpe),
                    pct(f.loc["joint_late"].gain, True),
                ]
            )
    for group, name in (
        ("full", "追加全组"),
        ("soft", "追加缓变"),
        ("same", "追加同规则"),
        ("simple", "追加同规则缓变"),
    ):
        for k, h in labels.items():
            f = z[
                (z.start == b) & (z.tag == group + "_" + k) & (z.selection == "rolling")
            ].set_index("mode")
            rows.append(
                [
                    name,
                    h,
                    result(f.loc["matched"], False),
                    number(f.loc["matched"].sharpe),
                    pct(f.loc["joint_late"].gain, True),
                ]
            )
    return table(
        ["选择范围", "选取方式", "胜率 / 收益 / 回撤", "夏普", "联合延卖收益"], rows, 2
    )


def intervals(b):
    pairs = data("resample", "pairs")
    wins = data("resample", "wins")
    rows = []
    for name in REP:
        y = pairs[(pairs.tag == name) & (pairs.start == b)]
        x = wins[(wins.tag == name) & (wins.start == b)].iloc[0]

        def pair(metric, ref="L45_U", days=20):
            p = y[(y.metric == metric) & (y.baseline == ref) & (y.block == days)].iloc[
                0
            ]
            return f"[{p.low:+.3f}, {p.high:+.3f}]"

        rows.append(
            [
                name,
                pct(x.lo) + "–" + pct(x.hi),
                pair("log_growth", "v4"),
                pair("log_growth"),
                pair("sharpe"),
                pair("dd"),
                pair("log_growth", days=0),
            ]
        )
    return table(
        [
            "方案",
            "胜率计数区间",
            "对 v4 对数差",
            "对 L45_U 对数差",
            "夏普差",
            "回撤差",
            "持仓轮次对数差",
        ],
        rows,
    )


def mult():
    rows = []
    for basis, t in [
        ("pooled", get("multiplicity", "test")),
        ("secondary", get("probe", "test")),
    ]:
        for _, b, title in PERIODS:
            for ref in ("v4", "L35", "L45_U"):
                z = t[(t.group == basis) & (t.start == b) & (t.baseline == ref)]
                rows.append(
                    [
                        "首轮子集" if basis == "pooled" else "追加全组",
                        title,
                        ref,
                        int(z.iloc[0]["count"]),
                        int(z.iloc[0]["unique"]),
                    ]
                    + [
                        f"{z.loc[z.block == day, 'p'].item():.4f}"
                        for day in (10, 20, 40)
                    ]
                )
    return table(
        ["位置集合", "窗口", "基准", "位置数", "不同路径", "10 日", "20 日", "40 日"],
        rows,
        3,
    )


def rolling(b):
    x = data("rolling", "relative")
    rows = []
    for tag in REP:
        f = x[(x.tag == tag) & (x.start == b) & (x.baseline == "L45_U")]
        rows.append(
            [tag]
            + [
                pct(f[(f.days == days) & (f["style"] == key)].iloc[0][col])
                for days, key, col in [
                    (126, "carry", "gain"),
                    (242, "carry", "gain"),
                    (242, "reset", "gain"),
                    (242, "carry", "sharpe"),
                    (242, "carry", "lower"),
                    (242, "reset", "maxdd"),
                ]
            ]
        )
    return table(
        [
            "方案",
            "126 日连续",
            "242 日连续",
            "242 日重启",
            "连续夏普较高",
            "连续回撤较低",
            "重启最大回撤",
        ],
        rows,
    )


def jitter(b):
    x = data("sensitivity", "jitter")
    rows = []
    for name in REP:
        subset = x[(x.start == b) & (x.tag == name) & (x.metric == "gain")]

        def read(col, base="L45_U", field="up"):
            return subset[(subset["case"] == col) & (subset.base == base)][field].item()

        rows.append(
            [
                name,
                pct(read("quotes")),
                pct(read("times")),
                pct(read("joint")),
                f"{100 * read('joint', field='median'):+.2f}",
                pct(read("small", "L45_U_fixed")),
                pct(read("large", "L45_U_fixed")),
            ]
        )
    return table(
        [
            "方案",
            "报价同扰",
            "时钟同扰",
            "报价/时钟/门限同扰",
            "合并差中位百分点",
            "单方小扰动",
            "单方大扰动",
        ],
        rows,
    )


def report():
    parts = [
        "# 寻参范围与可靠性检查",
        LIMIT,
        "[总览](README.md) · [年度](ANNUAL.md) · [买卖](RULES.md) · [贡献](DEPENDENCE.md) · [压力](RISK.md) · [复算](REPRODUCE.md)",
        "## 探索范围",
        "按各批网格或抽样位置相加为 20,330,917 个，包括 46,656 个初始时序位置、下表四批、7,560,000 个局部位置及 39,375 个追加位置。可能跨批重合、在行情上等价，或只是相同策略的静态对照。未把每个时间窗、压力、重复试算或每个持仓都乘进去。除列明的离散交叉外还用固定种子 Sobol 取样，没有穷尽连续参数，也不据此推断独立试验次数。",
        "先用[原计划](PLAN.md)固定两个评价窗和排序方向。区间分由年化对数增长、0.8 × (平滑胜率 − 0.5)、0.15 倍夏普、负 1.5 倍收盘最大回撤相加。平滑胜率为 (胜笔+5)/(已平仓+10)。基础总分按注册制后 40%、近期 60%，两个窗口重叠，近期得到额外权重。排序分只为探索服务，原始收益、风险和压力结果单列。",
        search(),
        "双窗统计指纹取收益、回撤、胜率、平仓、夏普、波动六项，两段各保留八位小数后计算。不代表全部日路径唯一。高值列可来自不同规则。上表组合阶段的两段收益极值不能拼成一个方案，Peak 是综合分高点。它的两侧额度额外乘 1.25 后仍受各侧上限限制，近期只有 3 次快侧续持。",
        "- [时间顺序小池](GRID.md)按四个报价、三种期限、三种强度、三种市场、三套门限、八种期限算法、三种分批触发及六种调拨做全交叉。\n- [组合阶段](COMBINE.md)改变持有日上限和升档、分支、持仓强度、弱市保护、止损、领涨和突破的报价、卖价上浮期、快慢仓预算、慢侧分批时间与比例、调拨公式和窗口。将分块代表按两窗摘要去重后，5,650 组各自做 128 个小扰动、64 个大扰动。\n- [局部网格](LOCAL.md)固定时钟、保护、基本额度和卖价，对 M、P、G、H 四族作邻域平均。前 3 族各 216 万个位置，H 族 108 万。首轮[锁定表](FREEZE.md)把 M40 作为缓变代表。该阶段已使用部分执行压力。\n- [追加说明](SECONDARY.md)用五种已看过的快侧方式分配给两条分支，与三组买价、三种慢侧比例、五种活跃窗、五种倾斜及七种过渡半宽全交叉。偏好分包含基础 30%、联合延卖 20%、盘中剔头尾五根 10%、完全撤开盘且查五根 10%、市场移正负 5 的较低分 15% 和逐个拒买日后的最低分 15%。GH45 是追加偏好分第一，GH40 是过渡半宽至少 20、倾斜最多 40 的第一。不能把评分内的压力再算作独立验证。\n- 所有 3,600 个同规则缓变位置中，99 个在两窗收益都高于 L45_U，只有 1 个还在两窗降低最坏单漏买的对数损失，0 个在两窗所有单漏买中始终保持领先。对应[追加结果](results/secondary/summary.csv)和[锁定后设计](PAIR.md)。",
        "## 仅凭过去能否选中",
        "比较 2017 至 2022 一次训练固定、先用该段再用注册制后至 2025-01-15 及至 2025 年末两次重选、每季用此前 726 个交易日重选。先物理截断输入，再形成参数表。换参只影响新单，已有持仓、待卖和已平仓历史跟随账户。近期单独开账的首套参数也按此前信息选。追加组使用相同的三个时点，参数设计本身看过评价窗。",
        "原分取训练期间基础分最高。压力分为原分 50%、卖出推迟一日 20%、盘中查五根但缺资料时保留日线 15%、训练段的前后半段各 7.5%。各项均值法先在其余维度上平均压力分，再拼每个维度各自最优的水平。下表给出这些规则在时间顺序下的实际结果。",
    ]
    for sample, b, title in PERIODS[::-1]:
        parts += ["### " + title, chronological(b, sample)]
    parts += [
        "近期初始小池重选最高约 +334.84%，季度重选最高约 +332.27%，低于 L45_U 的 +388.95%。看完结果后设计的追加组有少数选择略高于 L45_U，仍没有复现 GH45 的 +469.22%。这比单看整段高点更能说明选参风险。",
        "## 同步重抽与多重选择",
        "两策略共用日期块，8,192 次重抽，配对差为新方案减基准。下列为 20 日循环时间块下 2.5% 至 97.5% 分位，回撤差为小数，负值代表回撤较小。轮次按这一批方案中任一仍持仓的相邻区间合并，保留其间日历空档。GH 增加两组后重新划轮。胜率区间为按合并胜负计数的二项参考，交易相关时会过窄。重抽已有收益不会生成全新的机会或公告。",
    ]
    for _, b, title in PERIODS[::-1]:
        parts += ["### " + title, intervals(b)]
    parts += [
        "GH 两组对 v4 的配对对数差区间在零以上。对 L45_U 的区间都跨零。区间已经受历史择优影响，不能据此承诺样本外表现。",
        "### 在大量尝试中选最高值的影响",
        "同步抽取日历块，把各规则相对基准的每日对数差居中，每次取组内最大值，用 2,048 次重抽加一校正。数值为该组总对数增长最高点的单侧参考 p 值。首轮子集含 46,656 个时序位置、每族等距取 4,096 个局部位置和 13 个锁定代表。追加组覆盖全部 39,375 个位置。不同路径按日对数回报舍入至小数点后十位统计。",
        mult(),
        "这项检验用于整个集合中最高的对数收益，不对应某个指定方案的胜率或加权总分。未校正所有历史试验、重复看数据和后续选规则。尤其不能用对 v4 的结果证明 GH 优于 L45_U。",
        "## 滚动与参数敏感性",
        "前三列是高于 L45_U 累计收益的窗口比例。连续保留旧持仓，重启按各起点重新空仓。242 日连续窗口还比较夏普和回撤。注册制后有 646 个 242 日窗口，近期有 215 个。近期每个 242 日窗口都含 2025-12-05 至 2026-01-15 共同一段，不能称为 215 次独立胜利。",
        "每组参数做 4,096 个相同扰动，报价用正负 10 基点内的离散偏移，基准日和上限正负一日，强度及市况门正负五分内。单方扰动只动新规则，基准固定。大扰动另改保护、日期、倍率、分批和调拨等。比较收益严格高于 L45_U 的比例，平手不算赢。",
    ]
    for _, b, title in PERIODS[::-1]:
        parts += ["### " + title, rolling(b), jitter(b)]
    parts += [
        "追加小网格选定位置在任一维度改一个水平一共各 26 个相邻位置。近期两者的这些邻点都高于固定的 L45_U，但若比较双方同时扰动，结论明显变弱。GH40 抗市场分跳变好于 GH45，报价、时钟、门限合并扰动时表现反而更弱，不能把单项平滑等同于全面稳健。",
        "### 哪些参数不能随意改变",
        "上表单方大扰动改变快慢侧的多个参数，基准保留原封不动。近期 GH45 的收益中位降为约 +300.96%，只有 1.88% 超过固定 L45_U。用完全相同的 4,096 批扰动，分七组打开或关闭，逐一重放 128 种组合，按所有加入顺序分摊平均对数增长损失。前四个百分比列为各组分到的损失占比，全段指注册制后。与双方同时扰动的口径不同。",
        decompose(),
        "最大影响来自四个基准到期日。仅将 GH45 的慢侧领涨从第 7 日改到第 6 或第 8 日，近期累计收益分别降为 +405.41% 和 +408.81%。快侧突破从第 3 日改到第 4 日则略升至 +471.33%。在多个相邻条件共同变化时，收益和实际下单机会会一起改变。[全组合分解](results/breakdown/share.csv)及[单项扰动](results/breakdown/axis.csv)保留全部位置。分解没有再用来挑选参数。",
        "## 前视与复算边界",
        "- 对 887 个交易日逐日截断重建 75 列上游特征，核对每个前缀的衍生市况、历史信号活跃度和持仓输入，包括没有新首名的夜晚。确认 134 个可对应次日的信号。原官方验证包两段历史首名逐一对齐，分别为 318 与 145。此处只核对现有候选，未重建当年全部可交易证券、风险公告、披露时点和退市历史。\n- 两个关换股原型对原引擎 104 组日期和估价逐项核对。原慢侧突破若同价同日拆两单，先合并等价份额。新引擎每侧最多一仓，触发后不会撤销。正式六个对照独立沿用前轮实现。\n- 13 个初始研究账户和 2 个追加组合，在两窗口正常估价共 20,145 次账户前缀、7,470,360 个账户日，联合延卖再做同等数量核对。每个截断只留截至当天的行情、信号、预算和深度。另用不同写法逐张核对现金、份额、订单和结算，主账户最大差约 2.7×10⁻¹⁴，压力约 3.1×10⁻¹⁴。参数锁定后才有这种可重复性，不代表选参过程没有看过历史。\n- 初试查出复权平盘的浮点方向误差及半个百分点取整边界。给平盘加相对 1e−11 容差、市场零分加 1e−9 容差，消掉 1e−9 个百分点以内尾差后再取偶数，重新运行训练和前三批。原试算单独保存在 trial 前缀下，[修正比对](results/integrity/rerun.csv)保留差异。正式 v4、既往档案和上线参数没有改动。\n- 早期历史下策略有显著负收益。模拟不计成本与容量，忽略整手和账户金额。日线或分钟穿价不能证明排队、部分成交、盘前确认和真实卖出。历史资料已多轮参与选择。实际判断还需要在未用于本轮的后续日期冻结规则，再核对真实晨核和委托记录。",
    ]
    return join(parts)


def decompose():
    names = {
        "quotes": "买入和提价幅度",
        "clock": "四个基准日",
        "renew": "强弱、市况、续持上限及保护",
        "trail": "突破回撤和提价时钟",
        "stage": "分批份额和时点",
        "size": "额度倍率",
        "fund": "调拨参数",
    }
    x = get("breakdown", "share")
    rows = []
    for k, text in names.items():
        z = x[x["item"] == k].set_index(["tag", "start"])
        a = z.loc[("GH45", 20250116)]
        rows.append(
            [text]
            + [
                pct(z.loc[(tag, b)].fraction)
                for tag in ("GH40", "GH45")
                for b in (20230410, 20250116)
            ]
            + [pct(a.alone, True), pct(a.alone_above)]
        )
    return table(
        [
            "扰动范围",
            "GH40 全段",
            "GH40 近期",
            "GH45 全段",
            "GH45 近期",
            "只动本组的 GH45 近期中位收益",
            "高于固定 L45_U",
        ],
        rows,
    )
