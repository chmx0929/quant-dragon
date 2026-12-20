"""逐笔续持、分配和分支差异报告。"""

from __future__ import annotations

from .storage import get
from .tables import LIMIT, PERIODS, data, date, join, number, pct, result, table

NAMES = ["GH40", "GH45", "M40", "M45", "P45", "N45", "Peak", "C45"]
KEYS = {
    "renew": "快侧续持",
    "stage": "慢侧拆单",
    "allocate": "动态调拨",
    "brkH": "只把突破换成 H",
    "leadG": "只把领涨换成 G",
}


def toggles(b, mode="matched"):
    x = data("ablate", "ablate")
    d = x[(x.start == b) & (x["mode"] == mode)]
    rows = []
    for k in NAMES:
        f = d[d.tag == k].set_index("variant")
        rows.append(
            [k]
            + [
                pct(f.loc["rule" + q].gain, True)
                for q in ("111", "011", "101", "110", "000")
            ]
            + [pct(f.loc["rule111"].dd), number(f.loc["rule111"].sharpe)]
        )
    return table(
        [
            "方案",
            "完整",
            "关续持",
            "改各半",
            "慢侧不拆",
            "三项全关",
            "完整回撤",
            "完整夏普",
        ],
        rows,
    )


def attr(b, all_items=False):
    s = data("attribution", "summary")
    t = data("attribution", "remove")
    rows = []
    for k in ["GH40", "GH45"] if all_items else NAMES:
        for key in ["allocate", "stage", "brkH", "leadG"] if all_items else ["renew"]:
            name = k + " " + KEYS[key] if all_items else k
            u = s[(s.tag == k) & (s.start == b) & (s.change == key)].iloc[0]
            v = t[(t.tag == k) & (t.start == b) & (t.change == key) & (t.number == 2)]
            rows.append(
                [
                    name,
                    pct(u.without, True),
                    pct(u.with_policy, True),
                    f"{u.delta:+.4f}",
                    f"{u.positive}/{u.negative}",
                    pct(u.share2),
                    pct(u.share_positive),
                    pct(v.gain.item(), True) if len(v) else "—",
                ]
            )
    return table(
        [
            "规则",
            "关",
            "开",
            "对数增量",
            "正/负信号",
            "前二占净增",
            "前二占正项",
            "只关前二",
        ],
        rows,
    )


def fixed(b):
    f = data("timing", "constants")
    normal = data("performance", "summary")
    rows = []
    for k in ("GH40", "GH45", "M40", "M45", "P45", "N45"):
        h = f[(f.start == b) & (f["mode"] == "matched") & (f.tag == k)].set_index(
            "extra"
        )
        z = normal[
            (normal.tag == k)
            & (normal["sample"] == ("strict" if b == 20230410 else "recent"))
        ].iloc[0]
        rows.append(
            [k, pct(z.gain, True)]
            + [pct(h.loc[i].gain, True) if i in h.index else "—" for i in range(8)]
        )
    return table(["方案", "动态"] + [str(i) + " 晚" for i in range(8)], rows)


def nightly(b):
    y = data("timing", "summary")
    rows = []
    for k in ("GH45", "M45", "P45"):
        for stage, title in (("first", "到期"), ("later", "之后")):
            for accept in (1, 0):
                q = y[
                    (y.start == b)
                    & (y["mode"] == "matched")
                    & (y.tag == k)
                    & (y.step == stage)
                    & (y.yes == accept)
                ]
                if not len(q):
                    continue
                t = q.iloc[0]
                rows.append(
                    [
                        k,
                        title + " · " + ("续" if accept else "退"),
                        int(t.n),
                        int(t.up),
                        int(t.flat),
                        pct(t.avg, True),
                        pct(t["median"], True),
                        pct(t.minus_best, True),
                        int(t.changed),
                    ]
                )
    return table(
        [
            "方案",
            "实际处理",
            "判断数",
            "多留更高",
            "相同",
            "多留均值",
            "中位",
            "去掉最好一次",
            "后续买数改变",
        ],
        rows,
        left=2,
    )


def detail(b):
    d = data("ablate", "renewals")
    d = d[(d.start == b) & (d.tag == "GH45")].sort_values("buy")
    rows = []
    for x in d.itertuples():
        rows.append(
            [
                date(x.buy),
                x.symbol,
                "领涨" if x.leg == 0 else "突破",
                x.nights,
                date(x.otherwise),
                date(x.sell),
                pct(x.ret0, True),
                pct(x.ret, True),
                pct(x.weight),
                f"{x.log_delta:+.4f}",
                x.changed,
            ]
        )
    return table(
        [
            "买入",
            "股票",
            "分支",
            "续晚",
            "不续卖日",
            "实际模拟卖日",
            "不续股收益",
            "续后股收益",
            "快侧买款/净值",
            "账户对数差",
            "买数变化日",
        ],
        rows,
        left=3,
    )


def path():
    f = data("performance", "states")
    z = f[
        (f.tag == "GH45")
        & (f["sample"] == "recent")
        & (f.symbol == "002739.SZ")
        & (f.wallet == 0)
    ]
    rows = [
        [
            date(x.day),
            x.age,
            number(x.strength),
            number(x.market),
            "到上限，明日卖"
            if x.why1 == "end_cap"
            else "续一晚"
            if x.extended
            else "基准期内",
        ]
        for x in z.itertuples()
    ]
    return table(["收盘日", "第几日", "H12", "M7", "下一步"], rows)


def depend(b):
    z = get("independent", "summary")
    rows = []
    for k in ("GH40", "GH45", "M40", "M45", "P45"):
        f = z[(z.tag == k) & (z.start == b) & (z["mode"] == "matched")].set_index(
            "variant"
        )
        rows.append(
            [k]
            + [
                pct(f.loc[h].gain, True)
                for h in ["normal", "red", "fixed4", "weak", "fixed6", "whole"]
            ]
        )
    return table(
        [
            "方案",
            "原条件",
            "只看离峰",
            "第 4 日固定",
            "弱市且离峰",
            "第 6 日方案",
            "不分批",
        ],
        rows,
    )


def budget(b):
    d = get("budget", "shifts")
    rows = []
    for k in ("GH40", "GH45"):
        for shift in (-5, -1, 1, 5):
            z = d[(d.tag == k) & (d.start == b) & (d["shift"] == shift)].set_index(
                "source"
            )
            rows.append(
                [
                    k,
                    f"{shift:+d}",
                    pct(z.loc["allocation"].gain, True),
                    pct(z.loc["renewal"].gain, True),
                    pct(z.loc["together"].gain, True),
                    int(z.loc["allocation"].reset),
                    int(z.loc["renewal"].nights),
                ]
            )
    return table(
        [
            "方案",
            "平移分",
            "只动 M1",
            "只动 M7",
            "同时改",
            "分配变化日",
            "续持次数不同日",
        ],
        rows,
    )


def placebo(b):
    d = data("timing", "placebo")
    rows = []
    for tag in ("GH40", "GH45", "M45"):
        for sample in ("train", "seen"):
            h = d[
                (d.tag == tag)
                & (d.start == b)
                & (d["mode"] == "matched")
                & (d.basis == sample)
            ].set_index("subset")
            q = h.loc["all"]
            rows.append(
                [
                    tag,
                    "前期" if sample == "train" else "本窗",
                    int(q.extended),
                    number(q.extended_med),
                    pct(q.gain_med, True),
                    pct(q.gain_hi, True),
                    pct(q.gain_below),
                    int(q.hits),
                    pct(h.loc["similar"].gain_below) if "similar" in h.index else "—",
                ]
            )
    return table(
        [
            "方案",
            "分布",
            "实际续晚",
            "随机中位晚",
            "收益中位",
            "收益第 95 分位",
            "低于动态",
            "晚数相近组数",
            "相近时低于",
        ],
        rows,
        left=2,
    )


def report():
    f = get("reference", "annual")
    rows = []
    for k in (
        "L35",
        "C35",
        "C35_0",
        "C35_1",
        "C35_2",
        "L45_U",
        "C45",
        "C45_0",
        "C45_1",
        "C45_2",
    ):
        rows.append(
            [k]
            + [
                result(
                    f[(f.tag == k) & (f["sample"] == sample) & (f.year == 0)].iloc[0]
                )
                for sample, _, _ in PERIODS
            ]
        )
    parts = [
        "# 延长持仓的增益从哪里来",
        LIMIT,
        "[研究总览](README.md) · [买卖规则](RULES.md) · [年度对照](ANNUAL.md) · [成交和漏单](RISK.md) · [逐笔](trades.csv)",
        "## 只关闭主动换股",
        "C35 与 C45 分别从 L35、L45_U 关闭主动换股和同侧同步买新。后缀 0、1、2 分别再关闭续持、最多多留一晚、最多多留两晚。每格依次为盈利笔数/平仓数 · 胜率 / 收益 / 收盘回撤。",
        table(["原型", "注册制后", "直接竞价资料期"], rows),
        "单独关换股会降低这两套原规则的历史收益。GH 相对 L 的改进还包含续持规则、折价、慢侧比例及本金分配变化。不能把差额全归给取消换股。",
        "## 三个开关",
        "每次关一项都重算账户。关闭续持即基准到期不再延长，突破回落与保护保留。各半只在两侧都空时改本金比例。慢侧不拆即到期处理整笔领涨，突破不变。三项全关也保留各自买价、基本期限及其他保护。表中是各自累计收益，差值不可相加。",
    ]
    for _, b, title in PERIODS[::-1]:
        parts += [
            "### " + title,
            toggles(b),
            "同一组规则改用联合延卖压力。",
            toggles(b, "joint_late"),
        ]
    parts += [
        "## 续持、调拨和分批各自集中在哪里",
        "比较的是账户自然对数增长之差。按 1,024 个信号加入顺序重放，一半顺序与另一半相反，分别把交互影响分摊到每个信号日。包括原路径没买的日期。正负信号按边际贡献计数。前二占净增可以超过 100%，因为负项会抵消。只关前二是关闭该功能对贡献最大的两个信号的作用，再走全部机会，仍允许该日买股。直接漏掉两笔买单的测试见[成交和漏单](RISK.md)，两者不可混用。",
        "只把突破换成 H 以两支都用 G 为起点，保留 GH 的报价和分配。只把领涨换成 G 以两支都用 H 为起点。这里同用 G 或 H 与原 G45、H45 可能有不同的资金调拨。",
    ]
    for _, b, title in PERIODS[::-1]:
        parts += ["### " + title, attr(b), attr(b, True)]
    parts += [
        "GH45 近期续持前两项分别来自 2025-09-11 的 001389.SZ 和 2026-11-02 的 002739.SZ。只禁用这两次续持，账户仍高于完全不续持。慢侧分批的前两项为 2025-02-17 的 000516.SZ 和 2025-02-06 的 600111.SH，禁用后分批优势消失。突破另设 H 相对两支用 G 的正向差额集中于 2025-12-08 的 002046.SZ 和 2026-11-02 的 002739.SZ。",
        "## 逐晚和静态期限",
        "基准日后固定增加 n 晚，保留突破止损、弱市保护和实际成交限制。GH 静态上限取两支配置的较大值。空格表示未测。逐晚表仅比较当时能在到期和再留一晚间选择、且两条路径都有卖价的快侧交易。每次只改变这一笔的期限，允许实际卖出因穿价不足延期。G 首晚定级，后续变化为改动预定期限的反事实。",
    ]
    for _, b, title in PERIODS[::-1]:
        parts += ["### " + title, fixed(b), nightly(b)]
    parts += [
        "多留差价用较晚实际卖价除以较早实际卖价减一，按复权单位计。值为正说明多留更好。每笔可以多次出现，判断数不等于独立样本。买数变化日只查当日成交买单数，不保证其他日的权重、金额或两侧归属不变。",
        "### 与随机指定续持晚数比较",
        "每个信号预先抽一个静态期限，保留其他模块，重放 8,192 次。按两条分支分别从已平仓快侧的实现续持晚数抽样，包括没能走到到期日的零值。前期来自 2017 至 2022，本窗借用当前窗口分布仅作事后对照。提前回落和未买到会使实现晚数偏短。相近组按实际晚数差不超过 2 晚或总数的 20% 两者较大值筛选。这个二次筛选也只作解释，不能当作显著性或未来胜率。",
    ]
    for _, b, title in PERIODS[::-1]:
        parts += ["#### " + title, placebo(b)]
    parts += [
        "## 近期 GH45 全部续持事件",
        detail(20250116),
        "上述 12 次共 32 晚，9 次提高账户终值，3 次降低。把续持全部关掉，快侧会多买 2026-01-13 的 605162.SH 和 2026-08-18 的 002346.SZ。两者在不续持账中的对数贡献合计约 −0.0037，远小于续持净增约 0.2119。这个窗口的增益主要来自原持仓卖价和时点。持仓变化也会影响后续现金，单笔边际差不可无条件相加。",
        "### 002739.SZ 续满六晚",
        "2026-11-03 买入，原分支为突破。第 3 日起 H12 至少 10、M7 至少 −20 且没有更早的回撤或保护触发。本次快侧买款约占账户前收净值 59.11%。",
        path(),
        "11 月 13 日收盘即使用满六晚，16 日卖出。若不续持则 6 日卖出，快侧该股回报从约 +3.08% 变为 +15.41%，没有改变其他日期的买单数。仅不续这一笔，GH45 近期总收益降至 +431.26%。",
        "## 慢侧不读当晚首名",
        "原条件是第 4 日起离开峰值且当晚有首名时触发 80%。只看离峰删去首名条件。第 4 日固定直接触发。弱市且离峰按慢侧原 M5 为负。第 6 日方案直接移用 N45 的时钟，到第 6 日固定触发 80%，同日起才允许三日转弱触发 20%。其余报价、快侧评分与调拨保持原样。",
    ]
    for _, b, title in PERIODS[::-1]:
        parts += ["### " + title, depend(b)]
    parts += [
        "近期 GH 右侧 15 笔领涨只有 7 笔实际分在不同日期成交。两侧都不主动接新，保留首名标志主要改变慢侧何时卖出。单纯删除这个条件会把很多卖出提前，固定推迟到第 6 日能部分恢复收益。",
        "## 分配跳变",
        "只平移分配输入 M1，或只平移续持输入 M7。后一种先将各日 M5 平移并截断，再取三日均值。平移不重算市场门。分配变化日指两套都调拨但目标不同，续持次数不同日只比较每日实际续持数。",
    ]
    for _, b, title in PERIODS[::-1]:
        parts += ["### " + title, budget(b)]
    parts += [
        "2025-09-01 收盘 M1 约 −0.278。GH45 给快侧 95%，整体上移 1 分会变成 5%。这一次变动解释近期约 47.56 个百分点的终值收益差，单独改为 GH40 的 51% 则从 +469.22% 降为约 +445.97%。同样上移 1 分，GH40 近期收益少约 1.30 个百分点。仓位敏感性是真实的，即使选股和全部成交日未变。",
        "更细的对照见[逐笔停用](results/ablate/)、[原代表顺序归因](results/attribution/)、[追加归因](results/effects/)、[逐次调拨](results/budget/)、[慢侧独立性](results/independent/)与[逐晚选择](results/whenpair/)。",
    ]
    return join(parts)
