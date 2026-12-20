"""从独立归档生成说明。所有收益、年度、订单、续持和覆盖数据来自同一批持仓。"""

from __future__ import annotations

import json
import re
from functools import lru_cache

import numpy as np

from .. import tables
from ..inputs import DIRECT, FIRST, OLD
from ..tables import date, label, number, pct, result, table
from . import archive, grid

ROOT = archive.ROOT
GH = ("GH40", "GH45")
PURE = ("D6_40", "D6_45", "D7_40", "D7_45", "I", "IS", "IM", "Max", "Past", "Roll")
LIST = (*OLD, *GH, *PURE)
PERIODS = ((DIRECT, "直接竞价资料期"), (FIRST, "注册制后"))
LIMITS = "[历史资料限制](../../../docs/A21337_VALIDATION.md)适用于本页全部数字。历史模拟忽略成本、容量和整手，不能据此认定真实成交或未来收益。"


@lru_cache(maxsize=50)
def d(name):
    return archive.read("details", name)


def sch(name):
    return archive.read("search", name)


def sub(x, start, **kw):
    y = x[x.start == start]
    for k, v in kw.items():
        y = y[y[k] == v]
    return y.set_index("tag", verify_integrity=True)


def caption(b):
    return date(b) + " 至 2026-12-04"


def overview():
    z = d("summary")
    reg, auc = (sub(z, k) for k in (FIRST, DIRECT))
    return table(
        ["账户", "注册制后", "直接竞价资料期", "夏普，全段 / 近期"],
        (
            [
                label(k),
                result(reg.loc[k]),
                result(auc.loc[k]),
                number(reg.loc[k].sharpe) + " / " + number(auc.loc[k].sharpe),
            ]
            for k in LIST
        ),
    )


def totals():
    txt = [
        "# 独立退出方案与六个基准的分年度对照",
        LIMITS,
        "[结论、规则和现金变化](README.md) · [主报告年度表](../ANNUAL.md) · [本批年度 CSV](details/annual.csv) · [首根穿价分钟对照](details/price_annual.csv)",
        "两窗独立空仓启动，跨年承接。按同日同股合并，最后一份卖完记入卖出年。年度收益和年度最大收盘回撤均以上年末净值起算，窗口累计从各自空仓起点算。夏普按 242 个交易日年化，空仓日也计。表中每格按盈利笔数/平仓数、胜率、该年收益、到年末累计及年内回撤依次列示。",
    ]
    for b, title in PERIODS:
        txt.extend(["## " + title + "　" + caption(b)])
        for year in sorted(d("annual")[d("annual").start == b].year.unique()):
            x = sub(d("annual"), b, year=year)
            txt.append(
                "### "
                + ("全段" if not year else str(year) + " 年")
                + "　"
                + date(x.iloc[0]["first"])
                + " 至 "
                + date(x.iloc[0]["last"])
            )
            txt.append(
                table(
                    [
                        "账户",
                        "盈利/平仓",
                        "胜率",
                        "本段收益",
                        "自起点累计",
                        "最大回撤",
                        "夏普",
                    ],
                    (
                        [
                            label(k),
                            f"{v.w:.0f}/{v.n:.0f}",
                            pct(v.win),
                            pct(v.gain, True),
                            pct(v.cumulative, True),
                            pct(v.dd),
                            number(v.sharpe),
                        ]
                        for k in LIST
                        for v in [x.loc[k]]
                    ),
                )
            )
    return "\n\n".join(txt) + "\n"


def factor():
    rows = []
    for r in sch("summary").itertuples():
        if r.axis not in ("any", "extra", "fund"):
            continue
        name = {
            "any": ["全部"],
            "extra": ["慢侧不续", "慢侧逐晚 H12", "慢侧阶梯 H2", "慢侧市况升档 H6"],
            "fund": [
                "20 日 40/20",
                "20 日 45/0",
                "多窗 40/20",
                "三窗 40/40",
                "20 日 30/20",
                "仅市况 40/20",
            ],
        }[r.axis][max(0, r.level)]
        rows.append(
            [
                name,
                f"{r.n:,}",
                pct(r.r_q50, True),
                pct(r.a_q50, True),
                f"{r.v4_gain:,}",
                r.L45_U_gain,
                r.GH45_gain,
            ]
        )
    return table(
        [
            "分组",
            "位置",
            "全段收益中位",
            "近期收益中位",
            "双窗高于 v4",
            "双窗高于 L45_U",
            "双窗高于 GH45",
        ],
        rows,
    )


def stock_text(b):
    t = d("first_part")
    f = t[(t.tag == "GH45") & (t.start == b)]
    data = d("subsets")
    cases = data[(data.tag == "GH45") & (data.start == b)]
    idx = f[
        f.symbol.isin(
            ["600111.SH", "000516.SZ"] if b == DIRECT else ["603822.SH", "603507.SH"]
        )
    ]
    both = int(cases["mask"].max()) - sum(1 << j for j in idx["index"])
    gain = cases[cases["mask"] == both].gain.item()
    txt = f"原路有 {int((f.trigger > 0).sum())} 个提前触发。若其他持仓退出日变化，可能另有 {int((f.trigger == 0).sum())} 个信号触发。枚举 {len(cases):,} 个开关组合。只撤去 {'、'.join(idx.symbol)} 两笔资格，累计收益 {pct(gain, True)}。全撤为 {pct(f.off.iloc[0], True)}，全开为 {pct(f.base.iloc[0], True)}。"
    return [
        txt,
        table(
            [
                "买入",
                "持仓",
                "原触发日",
                "当晚首名",
                "平均对数贡献",
                "只停本笔后的收益",
                "买单数变化日",
            ],
            (
                [
                    date(v.buy),
                    v.symbol,
                    date(v.trigger),
                    v.next_name if v.trigger else "—",
                    f"{v.delta:+.5f}",
                    pct(v.omit_gain, True),
                    int(v.changed),
                ]
                for v in f.itertuples()
            ),
            left=4,
        ),
    ]


def stress(b):
    risk = sub(d("risk"), b, risk="same15")
    first = sub(d("price_summary"), b, bound="all")
    plain = sub(d("summary"), b)
    proof = sub(d("proof"), b)
    series = {
        m: sub(d("stress"), b, mode=m)
        for m in ("joint_late", "strictOpen", "hard", "M+1", "M-1")
    }
    info = table(
        [
            "账户",
            "原收益",
            "同波动 15%",
            "首根分钟",
            "联合延卖",
            "只认竞价",
            "无改善查五根",
            "市况平移 ±1 较差值",
        ],
        (
            [
                k,
                pct(plain.loc[k].gain, True),
                pct(risk.loc[k].gain, True),
                pct(first.loc[k].gain, True),
                *[
                    pct(series[m].loc[k].gain, True)
                    for m in ("joint_late", "strictOpen", "hard")
                ],
                pct(min(series["M+1"].loc[k].gain, series["M-1"].loc[k].gain), True),
            ]
            for k in (*GH, *PURE)
        ),
    )
    gap1 = sub(d("miss_relative"), b, degree=1)
    gap3 = sub(d("miss_relative"), b, degree=3)
    alone = sub(d("miss_summary"), b, degree=1)
    tail = table(
        [
            "账户",
            "前三笔占比",
            "分钟回撤",
            "不利顺序",
            "首根偏差单¹",
            "最差单漏",
            "共同漏一日胜",
            "共同漏三日胜",
        ],
        (
            [
                k,
                pct(plain.loc[k].top3),
                pct(proof.loc[k].minute),
                pct(proof.loc[k].adverse),
                int(proof.loc[k].post_gap),
                pct(alone.loc[k].low, True),
                pct(gap1.loc[k].above),
                pct(gap3.loc[k].above),
            ]
            for k in (*GH, *PURE)
        ),
    )
    x = sub(d("slow"), b)
    w = sub(d("changes"), b, change="off_fast")
    det = table(
        [
            "账户",
            "分开成交笔数",
            "慢侧续笔/续晚",
            "原累计",
            "只关慢侧续期",
            "只关快侧续期",
        ],
        (
            [
                k,
                int(v.different_days),
                f"{v.events:.0f}/{v.nights:.0f}",
                pct(v.gain, True),
                pct(v.off, True),
                pct(w.loc[k].gain, True),
            ]
            for k in (*GH, *PURE)
            for v in [x.loc[k]]
        ),
    )
    return [info, tail, det]


def fallback_table(b, phase="fallbacks"):
    z = archive.read(phase, "sensitivity")
    x = z[(z.start == b) & ((z.tag == "GH45") | (z.rule == "C45"))]
    names = {
        "off": "不续",
        "half": "各半",
        "C45": "换成 C45",
        "gentle": "缓变分配",
        "both": "不续且各半",
    }
    rows = []
    for (tag, rule), offs in x.groupby(["tag", "rule"], sort=False):
        q = offs.set_index("degree")
        worst = q.loc[3]
        rows.append(
            [
                tag,
                names[rule],
                pct(worst.raw, True),
                *[pct(q.loc[k].low, True) for k in (1, 2, 3)],
                pct(worst.full, True),
                int(worst.cases - worst.still_wins),
                worst.signals,
            ]
        )
    return table(
        [
            "方案",
            "仅改所选信号",
            "原值",
            "一日最低",
            "两日最低",
            "三日最低",
            "全部改",
            "三日未胜",
            "三日最低对应信号日",
        ],
        rows,
        left=2,
    )


def format_report():
    idx = sch("summary").iloc[0]
    txt = [
        "# 卖出完全独立于新首名后，还能保留多少收益",
        LIMITS,
        "[主研究](../README.md) · [六个基准和独立退出方案逐年对照](ANNUAL.md) · [追加计划](PLAN.md) · [参数原件](search/config.csv) · [主规则](../RULES.md)",
        "## 结果",
        "**快侧根据持仓和市况续持仍有研究价值。没有找到慢侧第二份也持续续期的稳定优势。** GH45 已取消新旧股比较和主动换入，但慢侧第一份会看当晚是否有合格首名。本批新增账户连这一标志也不用。D6_45 的两窗累计收益都高于原 L45_U，全段收盘回撤升至 9.36%，夏普由 3.03 降为 2.91。D7_45 近期更好，全段较弱。两者都是条件对照，不能据此在历史两段间选时切换。正式任务仍为 v4。",
        f"按[既定交叉](grid.py)算 {int(idx.n):,} 个位置，{int(idx.v4_gain):,} 个在两窗累计收益都高于 v4，{int(idx.L45_U_gain)} 个都高于 L45_U，全部来自慢侧到期不续。全组没有在两窗同时高于 GH45 的位置。若再把两窗的夏普更高、胜率不低且回撤不高同时作为诊断，超过 v4 的有 {int(idx.v4_risk):,} 个，超过 L45_U 的为 {int(idx.L45_U_risk)} 个。后一项用于展示取舍，没有当作硬性筛选。两窗重合，所测位置大量相关。这些比例不表示未来成功概率。追加位置和主研究存在重叠，分开报告。",
        "每格为盈利笔数/平仓数 · 胜率 / 累计收益 / 最大收盘回撤。两窗均至 2026-12-04，分别从 2023-04-10、2025-01-16 空仓开始，年间连续。严格估价和买卖限制与主报告相同。",
        overview(),
        "## 账户与规则",
        "- GH40 与 GH45 保留慢侧原分批。D6 两个版本仅将慢侧 80% 改成第 6 日固定触发，20% 也移至第 6 日才允许按三日转弱触发，第 7 日清余。D7 两个版本将慢侧 80% 放在第 7 日到期，20% 仍从第 5 日检查三日转弱，未转弱则第 7 日一起触发。后缀为快慢本金倾斜。所有触发最早次日才能成交。",
        "- I 按九个维度换档后的平滑综合分首选。用 M40 快侧续持，领涨两侧折让 50，突破快慢折让 20 与 10 基点。原 4/3 和 7/4 天时钟，慢侧 80% 第 6 日触发，余 20% 从第 6 日检查三日转弱。资金按 GH45。Max 为未作单轴平滑的综合分首选，慢侧首份 67%，其余与 I 相同。",
        "- IS 是平缓调拨且慢侧也可续的代表，快侧同 I，本金同 GH40。慢侧余量到期后每晚要求 H6 至少 10，M7 至少负 10 加已续晚数的 10 倍，上限三晚。IM 用同一慢侧续期，资金分配只看市场分，不再看首名历史。快侧按 GH40，慢侧领涨第 6 日到期，67% 第 5 日触发，余份第 5 日开始检查三日转弱。以上账户仅允许慢侧领涨余量额外续期。",
        "- Past 仅用 2017-01-03 至 2023-04-07 的收益选择一次。Roll 用各决策点之前最近 726 日在 2023-04-10、2025-01-16 和 2026 年首个交易日收盘后替换新单参数。旧仓和待执行单不受影响。先截断资料再选。设计网格前已看过近期情况，Past 和 Roll 都不能算独立盲测。其余四个首选已直接使用两窗成绩。[选中行](search/selection.csv)保留原编号和生效日，[训练区间与结果摘要](search/digests.csv)可查日期。",
        "## 九维全交叉的覆盖",
        "分组按慢侧续期方式和动态本金调拨方法分别统计，各分组不要相加。调拨栏的两数为倾斜和过渡半宽。多窗用最近 1 至 20 日每个窗口有首名的比例，三窗只看 5、10、20 日。首名历史均不含当日。全体报价、时钟、份额、早退档位的分布见[分轴表](search/summary.csv)。",
        factor(),
        "近期 IS 的慢侧有 5 笔续期，共 11 晚。逐笔单独撤销后，只有 001389.SZ 的续期提高了终值。全部关掉这些慢侧续期，收益从 +355.50% 回到 +372.91%。这不排除别的时段或其他慢侧规则有用。[慢侧逐笔反事实](details/slow_events.csv)保留每次停用后的账户。",
        "## 新首名的影响集中在哪几笔",
        "对 GH45 从新买入的旧仓身份出发，只切换该笔慢侧 80% 是否允许受新首名影响。每次重算全部现金、报价与后续机会。反复纳入因前一笔改变而新增的有效触发，直到组合不再出现新触发。按所有加入顺序算平均对数贡献，总和等于全开放相对全取消的自然对数增长差。原触发日为空表示只在别的路径发生。单项停用列从原账出发，不能相加。",
    ]
    for b, title in PERIODS:
        txt += ["### " + title, *stock_text(b)]
    txt.extend(
        [
            "**近期 2 月的衔接比 600111.SH 的个股盈亏更重要。** 原 GH45 在 2025-02-14 已把这笔卖完，2 月 18 日两侧都能接 000516.SZ，2 月 27 日两侧都能接 000959.SZ。D7_45 中，600111.SH 的末份拖至 2 月 19 日，只有快侧买到 000516.SZ。慢侧 2 月 20 日另买 002553.SZ，持有至 3 月 3 日，也错过 000959.SZ。原账在 2 月的两个开关带来正贡献，后面三次原触发的平均贡献为负。2024 年 10 月的两笔影响更大。只取消 603822.SH 这一笔资格，注册制后 GH45 收益降到约 +794.95%，回撤约 10.93%。这部分优势仍依赖机会衔接。",
            "## 估价、风险与漏单",
            "同波动用完整样本事后等比例缩小每日风险至 15% 年波动，不能用于事前下单。首根分钟指仍保留有证据的开盘成交价，其余按首根严格穿价分钟较不利的可行边界估价。市况平移同时改变调拨及续期输入。联合延卖在成交限制上另延卖一天。只认竞价要求有直接依据且买卖均能在开盘成交，无改善查五根完全撤去开盘改善并要求五根穿价。压力情景只是敏感性检验。[主研究口径](../RISK.md)有详细说明。",
            "¹ 首根偏差单只数 2025-01-16 起的估算价落在首根严格穿价分钟之外的成交。最差单漏为本方案逐个拒买一日后的最低累计收益。共同漏一日、三日胜指与 L45_U 同时漏买后的累计收益较高占比，包括双方都未买入的日期，和交易胜率含义不同。表格分别枚举 66 或 134 个可能有买单的日期，三日为 45,760 或 392,084 种。只用严格估价。分开成交笔数是慢侧两份在不同日实际卖出。",
        ]
    )
    for b, title in PERIODS:
        txt += ["### " + title, *stress(b)]
    txt.extend(
        [
            "## 不漏买整只股票，只让一到三次管理判断失效",
            "这组额外压力在看到前面结果后追加，不用于选参。与共同漏买不同，保持买入信号可用，只在所选信号生效时替换该笔规则。其他日子仍用原方案，现金和后续持仓逐日重算。对全部单日、两日和三日组合精确枚举。最差组合是事后寻找薄弱处，不能把这些日期作为实盘特例。",
            "不续仅拿掉快侧额外期限，其余卖点不变。各半仅影响原本可以调拨的时刻。缓变分配把 GH45 的该次调拨换成 GH40。C45 整笔换成 L45_U 禁用换股后的报价、调拨和退出，允许买单状态改变。三日未胜为低于或持平于未改 L45_U 的组合数，含双方原本不会买入的日期，和上面的共同漏买口径不同。数字均为严格估价。",
            "### 直接竞价资料期，共 45,760 种三日组合",
            fallback_table(DIRECT),
            "### 注册制后，共 392,084 种三日组合",
            fallback_table(FIRST),
            "[所有组合的摘要和最差位置](fallbacks/sensitivity.csv)与[逐日试算索引](fallbacks/manifest.json)同时保留。逐日结果的股票代码指信号首名，对应信号日收盘才确定，允许最终未成交。",
            "### 所有账户均按首根穿价分钟重估",
            "保留有直接依据的竞价改善，其余订单按当日首根严格穿价分钟的不利边界估算。每一组规则替换都重新撮合，再找最差日期，允许和全日界不同。C45 仍会读取原本的慢侧首名标记，用在 D6 或 D7 时属于整套规则回退，不能用来证明这些压力分支的卖出也独立。",
            "#### 直接竞价资料期",
            fallback_table(DIRECT, "minute"),
            "#### 注册制后",
            fallback_table(FIRST, "minute"),
            "近期若只关闭 2025-09-11 信号 001389.SZ 和 2026-11-02 信号 002739.SZ 的快侧续期，其他决策照旧，GH45 在两种估价下都剩 +392.74%。按当日不利界略高于 L45_U 的 +388.95%，按首根穿价分钟则低于 L45_U 的 +402.85%。若把这两次判断视为不可重复，全段严格估价下 GH45 也会降至 +794.86%，略低于 L45_U 的 +797.61%。这说明共同漏买能保持的排序未必经得起少数管理决策失效。",
            "近期首根分钟估价下，2,145 种两日不续场景只有 714 种造成终值变化，其中 1 种落后。三日不续有 66 种未胜，同样三个日期若只改为各半分配则所有组合均领先。这里的日期包含很多没有成交或没有续持的日子，各场景也高度重合，未胜占比不能当作未来失败概率。",
            "[首根分钟试算摘要](minute/sensitivity.csv) · [逐日与组合校验值](minute/manifest.json) · [两种估价的验证代码](fallback.py)。",
            "## 复核与文件",
            "只在卖出函数看到的当晚首名有无上做反事实改动，买入、此前历史和市场分保持原样。10 个独立退出账户在正常和联合延卖情景上合计 14,738 个持仓侧收盘判断全部不变。两个原 GH 对照的 2,880 个判断有 290 次变化，均在慢侧。这个数包含当晚已有待卖、或第一份已经卖出的原始条件计算，不等于新卖单的实际变化数。12 个账户每种情景各做 16,116 次逐日账户截断，另有独立现金与订单复算。持仓触发不变不代表参数没有过拟合，也不排除历史公告、调查结案、解禁和退市覆盖问题。",
            "在项目根目录运行下列命令。默认只读校验，加 --replay 时使用临时目录从本地历史包重算。不会改写旧表。",
            "```powershell\n$p = 'E:/anaconda3/python.exe'\n& $p -B -X utf8 -m research.renewal_v4_20261220.independent_exit\n& $p -B -X utf8 -m research.renewal_v4_20261220.independent_exit --replay\n```",
            "[选参索引](search/manifest.json) · [逐表索引](details/manifest.json) · [成交、判断和资金详表](details/detail.zip) · [翻转记录](details/flip.csv) · [首份开关](details/first_part.csv) · [压力](details/stress.csv) · [共同漏买](details/miss_relative.csv)。读取任意表可使用以下命令。",
            "```powershell\n& $p -B -X utf8 -c \"from research.renewal_v4_20261220.independent_exit.archive import read; print(read('details','deals').query('start == 20250116'))\"\n```",
        ]
    )
    return "\n\n".join(txt) + "\n"


def audit():
    grid.check()
    for key in ("search", "details", "fallbacks", "minute"):
        archive.compare(key)
    extra = archive.read("fallbacks", "sensitivity")
    single = archive.read("fallbacks", "single")
    assert len(extra) == 84 and len(single) == 14 * 200
    for v in extra[extra.degree == 1].itertuples():
        x0 = single[
            (single.tag == v.tag) & (single.start == v.start) & (single.rule == v.rule)
        ]
        assert abs(v.low - x0.gain.min()) < 1e-9 and len(x0) == v.cases
    assert np.all(extra.low <= extra.best)
    times = archive.read("minute", "sensitivity")
    anchors = d("price_summary")
    anchors = anchors[anchors.bound == "all"]
    assert len(times) == len(extra)
    for v in times.itertuples():
        period = anchors[anchors.start == v.start].set_index("tag")
        assert (
            abs(v.raw - period.loc[v.tag].gain) < 1e-8
            and abs(v.base - period.loc["L45_U"].gain) < 1e-8
        )
        assert v.cases == int(
            extra[
                (extra.start == v.start)
                & (extra.tag == v.tag)
                & (extra.rule == v.rule)
                & (extra.degree == v.degree)
            ].cases.item()
        )
    for z in (extra, times):
        pair = z[
            (z.start == DIRECT)
            & (z.tag == "GH45")
            & (z.rule == "off")
            & (z.degree == 2)
        ].iloc[0]
        assert str(pair.signals) == "20250911 20261102" and pct(pair.low) == "392.74%"
    assert pair.still_wins == 2144 and pair.changed == 714
    assert extra.cases.sum() == times.cases.sum() == 6287400
    x = sch("summary")
    for key, v in grid.AXES.items():
        assert x[x.axis == key].n.sum() == grid.SIZE and len(x[x.axis == key]) == len(v)
    assert x.iloc[0].L45_U_gain == 61 and x.iloc[0].GH45_gain == 0
    assert x[(x.axis == "extra") & (x.level > 0)].L45_U_gain.sum() == 0
    chosen = sch("selection")
    config = sch("config")
    for u in chosen.itertuples():
        assert (
            np.ravel_multi_index(
                tuple(int(getattr(u, k)) for k in grid.AXES), grid.SHAPE
            )
            == u.row
        )
    assert (config.slow_method > 1).all() and (config.slow_share > 0).all()
    cut = d("prefix")
    assert cut.cuts.sum() == 32232 and cut.rows.sum() == 11952576
    assert d("oracle").delta.abs().max() < 1e-10
    flips = d("flip")
    assert flips.left.sum() == 0
    for tags, tot, num in ((GH, 2880, 290), (PURE, 14738, 0)):
        a = flips[flips.tag.isin(tags)]
        assert a.total.sum() == tot and a.changed.sum() == num
    assert (d("summary").carry == 0).all()
    assert (d("summary").loc[d("summary").tag.isin(PURE), "switches"] == 0).all()
    assert (d("proof").no_minute == 0).all()
    assert (d("orders").query("action=='sell'").age >= 2).all()
    assert (d("evidence").query("frozen and side=='sell'").px == 0).all()
    for b, title in PERIODS:
        years = d("annual")
        main = sub(d("summary"), b)
        assert set(main.index) == set(LIST)
        for k in LIST:
            a = years[(years.tag == k) & (years.start == b) & (years.year != 0)]
            v = main.loc[k]
            assert v.w == a.w.sum() and v.n == a.n.sum()
            assert abs(np.prod(1 + a.gain) - 1 - v.gain) < 1e-9
            if k in (*GH, *OLD):
                old = tables.data("performance", "summary")
                old = old[
                    (old.tag == k)
                    & (old["sample"] == ("recent" if b == DIRECT else "strict"))
                ].iloc[0]
                np.testing.assert_allclose(
                    v[["gain", "dd", "n", "w", "sharpe"]].to_numpy(float),
                    old[["gain", "dd", "n", "w", "sharpe"]].to_numpy(float),
                    rtol=0,
                    atol=1e-9,
                )
            if k in OLD:
                continue
            h = d("deals")
            h = h[(h.tag == k) & (h.start == b)]
            assert len(h) == v.n and h.win.sum() == v.w
            assert abs(h.growth.sum() - np.log1p(v.gain)) < 1e-9
            assert not (h.sell <= h.buy).any()
        for k in GH:
            r = d("first_part")
            a = r[(r.tag == k) & (r.start == b)]
            grid0 = d("subsets")
            g = grid0[(grid0.start == b) & (grid0.tag == k)]
            assert len(g) == 2 ** len(a) and len(g) == (128 if b == DIRECT else 4096)
            assert (
                abs(
                    a.delta.sum()
                    - np.log1p(main.loc[k].gain)
                    + np.log1p(main.loc["D7_" + k[-2:]].gain)
                )
                < 1e-9
            )
    print("独立退出与全组合归因核对通过")


def compare():
    tags = (*OLD, *GH, "D6_45", "D7_45", "IS", "Past", "Roll")
    out = [
        "# 双 K 续持方案与六个基准的年度对照",
        "**离线研究，2026-12-04 截止。** 样本中快侧按强度和市况续持增加了收益，慢侧再续没有稳定改善。在下列 13 组中，GH45 的近期累计收益最高，但卖点和资金切换仍依赖少数日期。先保留线上 v4。"
        + LIMITS,
        "[选股及买卖点](../RULES.md) · [主研究](../README.md) · [取消慢侧首名条件及少数决策失效](README.md) · [成交与风险](../RISK.md) · [前视与过拟合](../VALIDATION.md)",
        "每格为 **胜率 / 该段累计收益 / 最大收盘回撤**。全段一列连续复利，年度相对于上年末。按同股同买日合并，末份卖出后记一次胜负。T+1，买卖须严格穿价，跌停封死延卖。两个窗口分别空仓起步，存在日期重叠。",
    ]
    names = {
        "D6_45": "D6_45 独立",
        "D7_45": "D7_45 独立",
        "IS": "IS 两侧续持",
        "Past": "注册制前选定",
        "Roll": "滚动重选",
    }

    def display(k):
        return names.get(k, label(k))

    annual = d("annual")
    for start, title in PERIODS:
        a = annual[annual.start == start].set_index(
            ["tag", "year"], verify_integrity=True
        )
        years = ([2025, 2026] if start == DIRECT else [2023, 2024, 2025, 2026]) + [0]
        labels = ["账户"] + [str(y) if y else "全段" for y in years]
        out.extend(
            [
                "## " + title + "　" + caption(start),
                table(
                    labels,
                    (
                        [display(k), *[result(a.loc[k, y], False) for y in years]]
                        for k in tags
                    ),
                ),
            ]
        )
    picks = d("price_summary")
    refs = {}
    for start, _ in PERIODS:
        refs[start] = (sub(d("summary"), start), sub(picks, start, bound="all"))
    rows = []
    for k in tags:
        yr, yrm = (x.loc[k] for x in refs[FIRST])
        re, rem = (x.loc[k] for x in refs[DIRECT])
        rows.append(
            [
                display(k),
                f"{int(yr.w)}/{int(yr.n)} · {int(re.w)}/{int(re.n)}",
                number(yr.sharpe) + " · " + number(re.sharpe),
                pct(yrm.gain, True) + " · " + pct(rem.gain, True),
                number(yrm.sharpe) + " · " + number(rem.sharpe),
            ]
        )
    out.extend(
        [
            "## 更换估价后再比单位风险收益",
            "每格依次为注册制后、直接竞价资料期。两种估价都只在存在可复核的竞价价量依据时认开盘改善。其余已穿价的委托，上两表按当日不利边界，这里另用首根穿价分钟内的不利边界。夏普按全部交易日含空仓日、242 日年化，无风险利率取零。",
            table(
                ["账户", "严格盈利/平仓", "严格夏普", "首根分钟收益", "首根分钟夏普"],
                rows,
            ),
            "## 如何读这些差别",
            "- **动态持有期限。** GH 快侧领涨第 4 日决定再留 0 至 3 晚，突破第 3 日起逐晚决定，最多 6 晚。慢侧领涨分 80% 与 20%，第 7 日处理余量。原 GH 不主动换股，首份仍可因当晚有首名且持仓离峰而提前退出。GH40 与 GH45 的分配方式不同。",
            "- **严格独立退出。** D6_45 与 D7_45 都取消上述首名条件。前者把 80% 的卖出定在第 6 日，另 20% 也从当晚查三日转弱。后者把 80% 留至第 7 日，另 20% 仍从第 5 日查转弱。IS 的慢侧领涨余份还能按强弱续期。所有时钟都在收盘判断，次日或更晚成交。",
            "- **样本内选择。** 直接竞价资料期只有两年左右。GH45 有 17 笔买入全由竞价支持，另 7 笔依靠盘中穿价。若只取消 001389.SZ 与 002739.SZ 的快侧续期，近期降至 +392.74%，两种估价与 L45_U 的排序相反。过去定参和滚动重选也已受研究设计影响，没有真正的盲测。",
            "[各年笔数、年初至今与自起点复利](ANNUAL.md) · [更多方案和原估价](../ANNUAL.md) · [年度原表](details/annual.csv) · [分钟估价原表](details/price_annual.csv)",
        ]
    )
    return "\n\n".join(out) + "\n"


def articles():
    return {
        "README.md": format_report(),
        "ANNUAL.md": totals(),
        "COMPARE.md": compare(),
    }


def verify():
    audit()
    assert archive.manifest() == json.loads((ROOT / "checksums.json").read_bytes())
    for doc, source in articles().items():
        assert source == (ROOT / doc).read_text(encoding="utf-8")
    for doc in ROOT.glob("*.md"):
        for path in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
            if not path.startswith("https://"):
                assert (ROOT / path).exists(), path
    print("追加报告与链接核对通过")
