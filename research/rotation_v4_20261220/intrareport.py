"""按实际表格重建时间相容度、旧仓风险、完整机会衔接与两种固定限额结果。"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from . import finalists
from .publication import ROOT, display, export, pct, stamp
from .storage import get
from .supplement import triple

EXTRA = {"L35_75": "L35 快侧上限 75%", "L45_U_75": "L45_U 快侧上限 75%"}
ALL = {**finalists.NAMES, **EXTRA}
KEYS = finalists.KEYS
FOCUS = ("L35", "L35_75", "L45_U", "L45_U_75")


@lru_cache(None)
def joined(kind):
    a = pd.concat([finalists.book(kind), get("cycles", kind)], ignore_index=True)
    if kind != "switches":
        assert set(a.tag) == set(ALL)
    return a


def hhmm(n):
    return f"{int(n) // 100:02d}:{int(n) % 100:02d}"


def line(*fields):
    return "| " + " | ".join(map(str, fields)) + " |"


def interval(name):
    return "、".join(stamp(t) for t in str(name).split())


def clock():
    a = get("footprint", "summary").set_index(["tag", "source"])
    s = get("footprint", "swaps")
    w = get("footprint", "orders")
    q = get("footprint", "risk").set_index(["tag", "source", "risk"])
    d = [
        "# 估价落在哪一分钟，换入是否会先占用现金",
        "",
        "[主要结果](README.md) · [时点检验约定](CLOCK_NOTE.md) · [风险上限](OVERLAP.md) · [开盘证据](AUCTION.md) · [历史数据限制](../../docs/A21337_VALIDATION.md)",
        "",
        "模拟期为 2023-04-10 至 2026-12-04，忽略费用、容量和整手。这里不靠分钟线选择信号、买价或卖价。日线估价是按限价、开盘证据和全日价格区间给出的模拟值。它有时落在首次穿价那一分钟的最高和最低之间，有时必须等到更晚才有对应的价格区间。",
        "",
        "## 1　第一根穿价分钟是否能解释模拟价",
        "",
        "严格估价。数量按账户和份额分开，同一张委托每天算一次，下面只数估计成交的份次。非竞价栏只指没有按竞价计价。区间外表示当天第一次严格穿过限价的分钟，最高、最低仍不包含该笔估价。后期指 2025-01-16 起。下午才相容栏包含首次穿价本就在下午的情况。",
        "",
        "| 方案 | 全部 | 竞价 | 非竞价 | 区间外 | 其中买 / 卖 | 其中后期 | 下午才穿价 | 下午才相容 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for k in KEYS:
        x = a.loc[k, "strict"]
        d.append(
            line(
                ALL[k],
                int(x["count"]),
                int(x.openings),
                int(x.regular),
                int(x.incompatible),
                f"{int(x.bad_buys)} / {int(x.bad_sales)}",
                int(x.post),
                int(x.cross_late),
                int(x.late),
            )
        )
    bad = w[(w.source == "strict") & (w.tag == "L35") & (w.gap > 0)]
    assert len(bad) == 72 and len(bad[bad.day >= 20250116]) == 1
    b = bad.loc[bad.gap.idxmax()]
    assert int(b.day) == 20250923 and b.symbol == "001389.SZ"
    d += [
        "",
        f"L35 共有 {len(bad)} 份估价与首次穿价分钟不相容，其中 71 份在撤去早期代理的区间内。另 1 份是 {stamp(b.day)} 的广合科技。卖限 {b['quote'] / 100:.2f} 元，开盘价 87.50 元的缓存没通过附加量价核对，严格估价按 {b.px / 100:.2f} 元。{hhmm(b.cross)} 分钟区间为 {b.lo / 100:.2f} 至 {b.hi / 100:.2f} 元，直到 {hhmm(b.compatible)} 才有分钟区间包含估价。不能由此推断当时实际卖到了 {b.px / 100:.2f} 元或必须等到下午。",
        "",
        "## 2　把成交时点的不确定性纳入回撤",
        "",
        "两种记账都保持同样的收盘净值。第一种在首次穿价的分钟记入日线估价。第二种从该分钟起等到区间首次包含估价才计入，简称相容时点。已经获得竞价支持的记录均按开盘处理。分钟回撤按分钟末计算，不利回撤再假定同一分钟内先到高点再到低点、多只股票同时取极值。两者都无法还原真正的委托和成交顺序。分钟峰值仓位按相容时点的分钟末总股票市值除以当时净值。",
        "",
        "| 方案 | 日终回撤 | 首穿分钟 / 不利 | 相容分钟 / 不利 | 峰值收盘仓位 | 峰值分钟仓位 | 相容不利低点日 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for k in KEYS:
        x = a.loc[k, "strict"]
        d.append(
            line(
                ALL[k],
                pct(x.dd),
                f"{pct(x.minute)} / {pct(x.bound)}",
                f"{pct(x.compatible)} / {pct(x.adverse)}",
                pct(x.max_held),
                pct(x.max_gross),
                stamp(x.worst_day),
            )
        )
    d += [
        "",
        "本组历史的持仓及交易日均有分钟记录，每个估价都能找到至少一个相容区间。等到价格相容只是给定日线估价后的路径诊断。实盘无法先知道全天最高和最低，更不能用日后找到的分钟数来选择当前是否卖出。",
        "",
        "## 3　L35 同一早晨申报，两单可能相隔很久",
        "",
        "竞价记 09:25，其他时间是分钟标签。旧股若拆两张取最后一张。快侧可用现金、实际换入买款均除以前一收盘组合净值。当日峰值指两侧合计。时间只是价格相容的最早分钟，不能据此证明真实委托已成交。",
        "",
        "| 日期 | 换出 → 换入 | 旧股 | 新股 | 最早相容先后 | 快侧现金 | 换入买款 | 当日分钟峰值 |",
        "|---|---|---:|---:|---|---:|---:|---:|",
    ]
    for t in s[(s.source == "strict") & (s.tag == "L35")].itertuples():
        how = (
            "买先"
            if t.new_time < t.old_last
            else "卖先"
            if t.new_time > t.old_last
            else "同时点不定序"
        )
        d.append(
            line(
                stamp(t.day),
                display(t.prior, t.day) + " → " + display(t.new, t.day),
                hhmm(t.old_last),
                hhmm(t.new_time),
                how,
                pct(t.cash),
                pct(t.used),
                pct(t.max_gross),
            )
        )
    d += [
        "",
        "3 次买在前、1 次卖在前、2 次同一时点。仅按这组时间估计，2 月 22 日有较长的双股重叠。2025 年 2 月 24 日即使只差几分钟，净值波动也会集中。模型已先用上晚现金预留，同一早晨的卖款不能用于换入。",
        "",
        "## 4　较近期的证据和风险归一",
        "",
        "近段严格估价只从 2025-01-16 空仓重开，分支历史也重新计数。三项按胜率 / 期间累计收益 / 日终最大回撤排列。动态留现沿用[原风险规则](RISK_TABLES.md)，只在空仓后按已知波动调节。与它并列的全段首分钟界限撤掉全部竞价标记，开盘穿价时改用首分钟不利价格边界，仍是历史模拟。",
        "",
        "| 方案 | 近段严格估价 | 平仓笔数 | 夏普 | 近段留现后收益 / 回撤 | 近段留现后夏普 | 全段首分钟界限 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for k in KEYS:
        x = a.loc[k, "recent"]
        z = q.loc[k, "recent", "15_242"]
        d.append(
            line(
                ALL[k],
                triple(x),
                int(x.n),
                f"{x.sharpe:.3f}",
                f"{pct(z.gain, True)} / {pct(z.dd)}",
                f"{z.sharpe:.3f}",
                triple(a.loc[k, "first_only"]),
            )
        )
    d += [
        "",
        "近段与全段有大幅重叠。近期交易和估价也已参与研究。整段与近期的开账差异仅作敏感性比较。",
        "",
        "[逐单时点](price_clocks.csv) · [全部换股时点](switch_clocks.csv) · [逐日分钟结果](results/footprint/) · [计算](footprint.py)",
        "",
    ]
    return "\n".join(d).encode()


def limits():
    a = get("overlap", "path").set_index(["tag", "cap"])
    b = get("overlap", "outcomes").set_index(["tag", "cap", "case"])
    s = get("overlap", "swaps")
    live = get("overlap", "risk").set_index(["tag", "cap", "risk"])
    names = [(k, 0) for k in KEYS[:6]] + [
        (k, t)
        for k in ("L35", "L35_part", "L35_U", "L45", "L45_U")
        for t in (62.5, 75, 100)
    ]

    def title(k, c):
        return ALL[k] if not c else f"{k}　{c:g}%"

    d = [
        "# 旧仓还在时到底给新股留多少钱",
        "",
        "[主要结果](README.md) · [约束说明](OVERLAP_NOTE.md) · [分钟与成交](FILL_TIME.md) · [整轮中断](CYCLES.md) · [历史数据限制](../../docs/A21337_VALIDATION.md)",
        "",
        "在已有的快侧决策中只把同侧旧股市值加新冻结款上限改为本侧净值的 62.5%、75%、100%。后者仍然不能借款。上限参与可换判断，剩余可用预算不足快侧净值 5% 时无法同步换入。市场波动及慢侧的原仓会影响总仓位，无法给实际成交后的组合仓位设定硬上限。不会强卖已有股票来满足比例。",
        "",
        "本页专门检验风险约束的代价，未按这些数重选。L35_75 和 L45_U_75 是两个原方案使用事先列出的中间上限。复核期为 2023-04-10 至 2026-12-04，不计费用、容量及整手。所有成交均为模拟。",
        "",
        "## 1　严格估价",
        "",
        "三项是胜率 / 累计收益 / 最大收盘回撤。持股加预留、分钟峰值、收盘峰值均按整个组合。最后一列是慢速验证过的动态留现，按可用的过去 242 日波动做调节，详见[风险比较](RISK_TABLES.md)。",
        "",
        "| 方案与快侧上限 | 胜率 / 收益 / 回撤 | 夏普 | 换入 | 持股加预留 | 分钟峰值 | 收盘峰值 | 最大一笔 / 前三 | 留现后收益 / 回撤 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for k, c in names:
        x = a.loc[k, c]
        z = b.loc[k, c, "strict"]
        r = live.loc[k, c, "15_242"]
        d.append(
            line(
                title(k, c),
                triple(x),
                f"{x.sharpe:.3f}",
                int(z.switch_buys),
                pct(z.tied),
                pct(x.max_gross),
                pct(x.max_held),
                f"{pct(z.top1)} / {pct(z.top3)}",
                f"{pct(r.gain, True)} / {pct(r.dd)}",
            )
        )
    d += [
        "",
        "L35 保留 75% 的快侧合计上限，严格估价仍换入 6 次，分钟仓位峰值减至 73.37%。常规回撤几乎没有变化。下表说明减小的主要是卖不出时的重叠敞口。在 62.5% 上限，部分换入不再有足够的预算，参与的交易也会有所不同。",
        "",
        "## 2　同日订单与旧仓卖不掉",
        "",
        "表内为累计收益 / 日终最大回撤。只拒新单不取消旧股卖单。半成指同步换股日当日卖单中各份首次可交易时，只收一半款，余份继续申报。延一天或两天只阻止该次同步换入所对应旧股的卖单，包括另一侧的同股，之后按原价时钟继续。下一次受阻从改变后的路径重新确定，不要求新买一定成交。",
        "",
        "| 方案 | 同步买全部失败 | 当日卖半成 | 旧股延一天 | 旧股延两天 | 延两天的最高收盘仓位 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for k, c in names:
        if c:
            cells = []
            for mode in ("new_failed", "half", "1", "2"):
                v = b.loc[k, c, mode]
                cells.append(f"{pct(v.gain, True)} / {pct(v.dd)}")
            d.append(line(title(k, c), *cells, pct(b.loc[k, c, "2"].peak)))
    d += [
        "",
        "## 3　逐次换入的买款与峰值",
        "",
        "买款以决定换股的前收净值为分母，分钟仓位按全组合相容时点估计。换入只列快侧的新股买款，同一日另一侧的常规买入另算。",
        "",
        "| 日期 | 旧股 → 新股 | L35 买款 | 限 75% 买款 | L35 分钟峰值 | 限 75% 分钟峰值 |",
        "|---|---|---:|---:|---:|---:|",
    ]
    m = s[s.tag == "L35"].set_index(["cap", "day"])
    for day in m.loc[100].index:
        v = m.loc[100, day]
        z = m.loc[75, day]
        assert v.new == z.new and v.prior == z.prior
        d.append(
            line(
                stamp(day),
                display(v.prior, day) + " → " + display(v.new, day),
                pct(v.used),
                pct(z.used),
                pct(v.max_gross),
                pct(z.max_gross),
            )
        )
    d += [
        "",
        "## 4　估价和成交压力下的收益",
        "",
        "各列为累计收益。近段从 2025-01-16 空仓重开。联合延卖用严格估价加开盘不利一分、其他单要求至少五根分钟线穿价，卖单推迟一天。最右栏不用开盘改善，任何成交都要求五根分钟线穿价。",
        "",
        "| 方案 | 原估价 | 严格估价 | 近段严格 | 联合延卖 | 无开盘改善且五根穿价 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for k, c in names:
        d.append(
            line(
                title(k, c),
                *[
                    pct(b.loc[k, c, m].gain, True)
                    for m in ("main", "strict", "recent", "late", "hard")
                ],
            )
        )
    d += [
        "",
        "限制叠仓能降低换入与旧仓并存时的最大用款。它无法避免失去某次常规买入，也没有改变候选股本身和过拟合问题。[各档年度结果](overlap_annual.csv) · [相同日历干预](results/overlap/outcomes.csv) · [逐轮压力](CYCLES.md) · [复核代码](overlap.py)",
        "",
    ]
    return "\n".join(d).encode()


def rounds():
    a = get("cycles", "blocks")
    p = get("cycles", "impact").set_index(["source", "tag", "against", "depth"])
    n = get("cycles", "pairs").set_index(["source", "tag", "against"])
    y = joined("annual").set_index(["tag", "source", "year"])
    deals = joined("deals")
    d = [
        "# 同一段机会连着赚到的钱有多少",
        "",
        "[结论](README.md) · [分轮约定](CYCLES_NOTE.md) · [叠仓上限](OVERLAP.md) · [分钟顺序](FILL_TIME.md) · [原始数据限制](../../docs/A21337_VALIDATION.md)",
        "",
        "从 2023-04-10 到 2026-12-04。取六个原对照和八个动态方案。在相同估价下，从其中任一账户首次买入，到 14 个账户同一天收盘全部无持股，记为一轮。只要还有一方持股就不拆分。原估价 46 轮，严格估价 47 轮。各轮开始时的资金和分支历史来自之前的结算。分轮只用于事后诊断，不能作为换股或何时买入的条件。费用、容量及整手均未考虑。",
        "",
        "## 1　一个延长持有决定为何如此重要",
        "",
        "严格估价下，2024 年 9 月 20 日至 10 月 8 日这一轮对 L35 相对双 K 四日最有利。虽然有 5 个潜在买入日，两个账户各自只实际买过一只铜峰电子。该笔走的是平台突破分支。两边买价相同，差别主要来自快侧何时卖出。",
        "",
        "| 方案 | 买日 | 首次回款 | 卖完 | 买款占前收净值 | 个股合并收益 | 本轮对数贡献 |",
        "|---|---|---|---|---:|---:|---:|",
    ]
    for k in ("KK4", "L35", "L45_U", "L35_75", "L45_U_75"):
        m = deals[
            (deals.source == "strict")
            & (deals.tag == k)
            & (deals.buy.between(20240920, 20241008))
        ]
        assert len(m) == 1
        v = m.iloc[0]
        assert v.symbol == "600237.SH" and v.leg == 1
        d.append(
            line(
                ALL[k],
                stamp(v.buy),
                stamp(v["first"]),
                stamp(v.sell),
                pct(v.fraction),
                pct(v.ret, True),
                f"{v.growth:+.5f}",
            )
        )
    d += [
        "",
        "9 月 24 日为持有第 3 日。双 K 四日快侧按期触发，次日卖出。L35 当晚持仓强度 59.97，候选质量 16.04，市场 87.27。新股没有领先，持仓与市场允许延长。9 月 24、25、26、27 日四个收盘都续期。9 月 30 日已用满 4 日，下一交易日 10 月 8 日尝试卖出。慢侧在 9 月 26 日卖完。严格估价两侧买价为 5.04、5.05 元，双 K 四日分别以 5.13、5.14 元退出，L35 分别按 6.00、5.14 元退出。涨跌、节假日和后续穿价只用于结算。这是一笔历史案例，无法证明在别的假期也有同样的结果。",
        "",
        "## 2　原有资金链上的分轮贡献",
        "",
        "先按各轮起止净值计算自然对数差。严格估价下列出 L35 相对双 K 四日贡献最大和最小的各 4 轮。各项是对数单位，能逐轮相加。该数并非个股收益率。",
        "",
        "| 轮次 | 起始买入 | 同时空仓 | 可买日 | 双 K 四日 | L35 | L35 减双 K | L35 限 75% | L45_U |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    z = a[a.source == "strict"].copy()
    z["diff"] = z.L35 - z.KK4
    for v in pd.concat([z.nlargest(4, "diff"), z.nsmallest(4, "diff")]).itertuples():
        d.append(
            line(
                v.seq,
                stamp(v.first),
                stamp(v.last),
                v.possible,
                *[f"{r:+.4f}" for r in (v.KK4, v.L35, v.diff, v.L35_75, v.L45_U)],
            )
        )
    d += [
        "",
        "## 3　取消完整机会，重新结算",
        "",
        "对每轮涉及的日历从头重跑。撤掉这一轮内所有买单，包括原本没申报的日期，后面允许接别的票、改变盈亏历史、报价和仓位。每个账户用相同的干预日期。先比较每次只撤一轮，表内原路径领先 / 持平 / 落后，是原本每轮自己的对数贡献比较。重跑领先数则反映整段累计收益。最差是相对净值比最小，不保证回撤也恰好最差。",
        "",
        "| 估价 | 方案 | 原路径领先 / 持平 / 落后 | 重跑领先数 | 最不利轮起日 | 重跑收益 | 双 K 四日收益 | 相对终值差 |",
        "|---|---|---:|---:|---|---:|---:|---:|",
    ]
    for mode, name in (("main", "原估价"), ("strict", "严格")):
        for k in FOCUS:
            v = n.loc[mode, k, "KK4"]
            x = p.loc[mode, k, "KK4", 1]
            d.append(
                line(
                    name,
                    ALL[k],
                    f"{v.positive} / {v.neutral} / {v.negative}",
                    f"{int(v.beats)}/{int(x.n)}",
                    interval(x.worst_dates),
                    pct(x.worst_gain, True),
                    pct(x.worst_control, True),
                    pct(np.expm1(x.worst), True),
                )
            )
    d += [
        "",
        "严格估价原路径中 L35 只在 20 轮领先双 K 四日，9 轮持平、18 轮落后。单独错过任一整轮时，全段仍小幅领先，最低只余约 0.68%。原估价下只需要少 2024 年 9 月的铜峰电子一轮就会转为落后。",
        "",
        "| 严格估价 | 撤掉轮数 | 组合数 | 收益领先占比 | 回撤更小占比 | 夏普更高占比 | 最差的起始日组合 | 最差相对终值差 |",
        "|---|---:|---:|---:|---:|---:|---|---:|",
    ]
    for k in FOCUS:
        for depth in (2, 3):
            x = p.loc["strict", k, "KK4", depth]
            d.append(
                line(
                    ALL[k],
                    depth,
                    f"{int(x.n):,}",
                    pct(x.gain_share),
                    pct(x.safer),
                    pct(x.sharpe),
                    interval(x.worst_dates),
                    pct(np.expm1(x.worst), True),
                )
            )
    d += [
        "",
        "最不利的两轮为 L35 的 2024 年 9 月 20 日和 2025 年 8 月 14 日起的两轮。后者含 8 月 19 日接中兴通讯。L35 重跑后收益 +593.80%，双 K 四日 +634.59%，期末净值落后 5.55%。L45_U 连续排除任意两轮仍有微弱优势，但同样扛不住最不利的三轮。枚举高度重复，尾部是历史反事实，不能据比例推断未来领先概率。",
        "",
        "## 4　与其他对照同时中断",
        "",
        "各单元格为严格估价下共同撤去三轮时，累计收益更高的组合比例 / 最不利相对终值差。",
        "",
        "| 方案 | v4 | K15W | 双 K 四日 | L35 关闭快侧换股 |",
        "|---|---:|---:|---:|---:|",
    ]
    for k in FOCUS:
        cells = []
        for b in ("v4", "K15W", "KK4", "L35_hold"):
            v = p.loc["strict", k, b, 3]
            cells.append(f"{pct(v.gain_share)} / {pct(np.expm1(v.worst), True)}")
        d.append(line(ALL[k], *cells))
    d += [
        "",
        "## 5　快侧上限 75% 的两项固定压力结果",
        "",
        "同一买卖配置仅改变快侧叠仓上限。每格为胜率 / 期内累计收益 / 最大收盘回撤。原有 6 个对照详见[年度对照](README.md)。",
        "",
        "| 年度 | 方案 | 原估价 | 严格估价 | 严格胜笔 / 平仓 | 严格夏普 |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for year in (0, 2023, 2024, 2025, 2026):
        for k in ("KK4", *FOCUS):
            x = y.loc[k, "strict", year]
            d.append(
                line(
                    year or "全段",
                    ALL[k],
                    triple(y.loc[k, "main", year]),
                    triple(x),
                    f"{int(x.w)}/{int(x.n)}",
                    f"{x.sharpe:.3f}",
                )
            )
    d += [
        "",
        "L35 限 75% 后仍在 2023 年 8 月 29 日漏买时出现约 18.04% 的收盘回撤。L45_U 限 75% 约为 18.05%。压缩同步买款缓解的是两单并存风险。原首名、单笔普通买入、旧仓卖不掉和高点筛选的问题依然存在。",
        "",
        "[每轮起止与对数贡献](cycle_blocks.csv) · [共同撤单比较](cycle_impact.csv) · [全部 27 项](complete_annual.csv) · [限额账户逐笔取消](results/cycles/miss.csv) · [复算代码](cycles.py) · [叠仓敏感性](OVERLAP.md)",
        "",
    ]
    return "\n".join(d).encode()


def make():
    caps = get("overlap", "annual")
    yr = joined("annual").copy()
    yr.insert(1, "方案", yr.tag.map(ALL))
    cols = "tag 方案 source year first last w n win gain cumulative dd peak trough recovered sharpe vol mean_gross max_gross worst".split()
    o = get("footprint", "orders")
    return {
        "FILL_TIME.md": clock(),
        "OVERLAP.md": limits(),
        "CYCLES.md": rounds(),
        "price_clocks.csv": export(o[o.source == "strict"]),
        "switch_clocks.csv": export(get("footprint", "swaps")),
        "cycle_blocks.csv": export(get("cycles", "blocks")),
        "cycle_impact.csv": export(get("cycles", "impact")),
        "complete_annual.csv": export(yr[cols]),
        "overlap_annual.csv": export(caps),
    }


if __name__ == "__main__":
    files = make()
    if any((ROOT / f).exists() for f in files):
        raise FileExistsError("仅首次生成，不覆盖已经归档的表")
    for f, buf in files.items():
        with (ROOT / f).open("xb") as fp:
            fp.write(buf)
