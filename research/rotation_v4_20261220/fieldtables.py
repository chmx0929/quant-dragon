"""二次核验口径和规则归因的可读表。数字取自各阶段的冻结输出。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .publication import CORE, LABELS, ROOT, chosen, display, export, pct, stamp
from .storage import get
from .supplement import block, both, index, triple

NAMES = {
    "fast": "快侧领涨 6 改 4",
    "slow": "慢侧领涨 6 改 7",
    "extend": "快侧强势续期",
    "protect": "快侧利润保护",
    "split": "慢侧分批与转弱",
    "rotate": "快侧换股整体",
    "budget": "渐变调拨",
    "sale": "　其中提前卖",
    "entry": "　其中同步买",
}
NAV = "[研究结论](README.md) · [主段逐年](ANNUAL.md) · [交易规则](APPROACH.md) · [风险解读](RELIABILITY.md) · [数据限制](../../docs/A21337_VALIDATION.md)"
REP = (*CORE[:6], "H10", "L35_hold", "L35_part", "L35", "L35_U")


def proofs():
    root = "auctionproof"
    y = get(root, "annual")
    g = get(root, "gaps")
    m = index(y[(y.proof == "volume") & ~y.reject_titles], "mode", "year")
    t = index(y[y.year == 0], "proof", "mode", "reject_titles")
    p = index(get(root, "recent"), "mode", "year")
    risks = index(get(root, "risk"), "mode", "risk")
    clean = index(chosen("annual"), "year")
    docs = [
        "# 竞价量价再核对与逐年对照",
        "",
        NAV,
        "",
        "起点、交易数量归并、年度回撤、费率和容量假设与主表相同。用本地另一份含开高低收的历史开盘缓存缩小原先允许开盘价的范围。缓存与正式任务取得的单价竞价原件字段不同，只用于压力检验。这里的“严格估价”统一指下述第 3 种情形。",
        "",
        "1. **原估价**沿用旧对照允许的早期竞价代理，便于逐笔复现。",
        "2. **加验量价**另按[线上价量校验公式](../../online/a21337/prints.py)检查正量、正额、价格与开盘相符，且金额除以数量与竞价价之差不超过 0.011 元和竞价价千分之一中较大者。不删除早期代理。校验失败撤掉开盘价格改善。仍需严格穿价，买价按限价与最高价较低者，卖价按限价与最低价较高者。",
        "3. **严格估价**再放弃 2025-01-16 前的代理开盘改善。保留全部早期交易日和其他严格穿价成交，不要求每张订单都必须开盘撮合。",
        "4. **联合**在严格估价上对直接开盘取不利一分，非开盘还要求至少五根可核对的分钟线严格穿价。**联合延卖**再将每份卖单首次申报延后一天。",
        "5. **同价**还要求第二份开盘缓存的开高低收完全相同，只作极端压力。**无改善**撤销全部开盘改善。",
        "",
        "初始资金为 1，不计容量、费用和整手。严格估价和原估价都没有实际下单回执。整段为 2023-04-10 至 2026-12-04，年度首尾均是部分年份。表中三项并列时为胜率 / 期内累计收益 / 最大收盘回撤。",
        "",
    ]
    block(
        docs,
        "1　估值依据逐层收紧",
        "按完全相同的 23 个方案重走历史。前六项为指定对照。",
        ["原估价", "加验量价", "严格估价", "联合", "联合延卖"],
        lambda k: [triple(clean.loc[k, 0])]
        + [
            triple(m.loc[k, mode, 0])
            for mode in ("matched", "direct", "joint", "joint_late")
        ],
        tuple(LABELS),
    )
    docs += [
        "## 2　原估价未通过第二份缓存量价公式的卖出",
        "",
        "同日同股可涉及两侧和多个方案，同一行情只列一次。金额除以数量及价格的单位为元。全部受影响的份次见[差异表](auction_gaps.csv)。",
        "",
        "| 日期 | 证券 | 竞价价 | 金额 / 数量 | 容差 | 日低 | 涉及方案 |",
        "|---|---|---:|---:|---:|---:|---|",
    ]
    for (day, sym), group in g.groupby(["day", "symbol"]):
        row = group.iloc[0]
        assert set(group.action) == {"sell"} and not group.volume.any()
        keys = "、".join(t for t in LABELS if t in set(group.tag))
        docs.append(
            f"| {stamp(day)} | {display(sym, day)} {sym} | {row.price:.2f} | {row['mean']:.6f} | {row.limit:.5f} | {row.low / 100:.2f} | {keys} |"
        )
    docs += [
        "",
        "L35 的 2025-09-23 广合科技按旧证据卖在 87.50 元，第二份缓存金额除以数量为 87.591229 元，偏差略超 0.08750 元。旧限价 76.61 元低于日低 80 元，撤开盘改善后取 80 元。该结果衡量估值敏感性，不能据此断定真实卖价。",
        "",
    ]
    for i, year in enumerate((2023, 2024, 2025, 2026), 3):
        block(
            docs,
            f"{i}　{year} 年",
            "收益以年初或启动净值为分母。最后两列为严格估价自研究起点的累计收益和该年夏普。",
            ["原估价", "加验量价", "严格估价", "胜笔/平仓", "起点以来", "夏普"],
            lambda k: [
                triple(clean.loc[k, year]),
                triple(m.loc[k, "matched", year]),
                triple(m.loc[k, "direct", year]),
                f"{int(m.loc[(k, 'direct', year), 'w'])}/{int(m.loc[(k, 'direct', year), 'n'])}",
                pct(m.loc[(k, "direct", year), "cumulative"], True),
                f"{m.loc[(k, 'direct', year), 'sharpe']:.3f}",
            ],
            REP,
        )
    block(
        docs,
        "7　开盘估值、风险标题与重新开账",
        "以下按累计收益 / 最大收盘回撤排列。从严标题一栏再禁买 15 个出现预警的日期。最后一列仅把开账日移到直接竞价段起点，不承接之前交易史。",
        ["严格且跳过预警", "严格且同价", "无改善", "2025-01-16 重启"],
        lambda k: [
            both(t.loc[k, "volume", "direct", True]),
            both(t.loc[k, "flat", "direct", False]),
            both(t.loc[k, "none", "matched", False]),
            both(p.loc[k, "direct", 0]),
        ],
    )

    def risk(k):
        raw, unit, live = [
            risks.loc[k, "direct", kind] for kind in ("raw", "same15", "15_242")
        ]
        return [
            pct(raw.vol),
            f"{raw.sharpe:.3f}",
            both(unit),
            both(live),
            pct(live.vol),
            f"{live.sharpe:.3f}",
        ]

    block(
        docs,
        "8　严格估价的单位风险比较",
        "等波动只作事后刻度。动态留现用已知 242 日收益，只有全空后调整。细节见[风险附表](RISK_TABLES.md)。",
        ["年化波动", "夏普", "事后同为 15%", "动态留现", "留现后波动", "留现后夏普"],
        risk,
    )
    minute = get("minuteprice", "annual")
    minute0 = index(minute[minute.year == 0], "proof", "mode")
    block(
        docs,
        "9　用开盘分钟衡量不确定性",
        "第一根有效分钟只用于已开盘严格穿价的委托。买取分钟最高与买限较小者，卖取分钟最低与卖限较大者。同价要求首根分钟高低相等，否则沿用全日边界。第一列早期用全日边界，中间两列早期用相应分钟替代，这三列后期均要求通过量价校验。最后一列全部时期只参考第一根分钟，取消竞价标志的价格改善。各列均列胜率 / 累计收益 / 最大收盘回撤。",
        ["严格估价", "早期首根同价", "早期首根界限", "全段首根界限"],
        lambda k: [triple(m.loc[k, "direct", 0])]
        + [
            triple(minute0.loc[k, proof_name, n])
            for proof_name, n in [
                ("volume", "first_equal"),
                ("volume", "first_minute"),
                ("none", "first_only"),
            ]
        ],
        CORE,
    )
    docs += [
        "主估价和分钟估价可能改动后续的卖出日、买入预算与十二笔历史，这些结果并非严格的统计上下界。由 09:30 或 09:31 第一根有效分钟形成的较窄区间，依赖订单已按时有效且开盘可成交的假设。[分钟估价逐年数值](minute_annual.csv)与[分钟逐单区间](minute_orders.csv)不提供真实回执。",
        "",
    ]
    docs += [
        "## 数据位置",
        "",
        "[所有 23 个方案的年度与压力](auction_annual.csv)中 proof 为 volume、mode 为 direct、reject_titles 为 False 对应严格估价。year 为 0 表示全段，gain 为当期收益，cumulative 为起点至期末累计，dd 为回撤。数值以小数保存。[委托估价变化](auction_orders.csv)中的报价和价格按分存储，方向以 action 标记。仅展示量价校验和严格估价。其余旧证据见[原始委托](orders.csv)。",
        "",
    ]
    return {
        "AUCTION.md": "\n".join(docs).encode(),
        "auction_annual.csv": export(y),
        "minute_annual.csv": export(minute),
        "minute_orders.csv": export(get("minuteprice", "entries")),
        "auction_gaps.csv": export(g),
        "auction_orders.csv": export(get(root, "orders")),
    }


def allocations():
    docs = [
        "# 从双 K 四日到 L35 的七项改动",
        "",
        NAV,
        "",
        "两个端点保持不动。按[分解约定](BRIDGE_NOTE.md)，在每种行情下重放 128 种改动组合，另用 64 种旧股按计划卖、同步买单失效的组合拆开换入贡献。下表的平均贡献为所有 5,040 种加入顺序的 Shapley 值。每一项有 64 种其他开关背景，背景会共用交易。增加或减少的背景数只描述方向，不给出独立概率。",
        "",
        "对数差用自然对数计算，如 0.0665 表示期末净值的比值约为 exp(0.0665)，相对高约 6.9%。不能把它解释为日内收益或累计收益相差 6.65 个百分点。回撤贡献为原回撤减新回撤，正代表减轻。胜率、回撤列以百分点表示。最后加入的列对应其他项全开时的单项差异。",
        "",
    ]
    all_entries = []
    for j, (section, title) in enumerate(
        [("bridge", "主估价"), ("stability", "严格估价")], 1
    ):
        a = get(section, "effects").query("origin==20230410 and mode=='matched'")
        summary = (
            get(section, "check")
            .query("origin==20230410 and mode=='matched' and year==0")
            .set_index("metric")
        )
        entries = get(section, "entries").copy()
        entries.insert(
            3, "简称", [display(x.symbol, x.signal) for x in entries.itertuples()]
        )
        all_entries.append(entries.assign(source=section))
        view = a[a.year == 0].set_index(["rule", "metric"])
        docs += [
            f"## {j}　{title}",
            "",
            "| 改动 | 对数贡献 | 胜率变化 | 回撤改善 | 夏普变化 | 最后加入时的对数差 | 对数上升 / 下降 |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]

        def row(k, ds, last, count):
            return f"| {k} | {ds[0]:+.4f} | {ds[1] * 100:+.2f} | {ds[2] * 100:+.2f} | {ds[3]:+.3f} | {last} | {count} |"

        cols = ["log", "win", "safer", "sharpe"]
        for k, n in NAMES.items():
            item = view.loc[k, "log"]
            values = [view.loc[(k, c), "average"] for c in cols]
            docs.append(
                row(
                    n,
                    values,
                    f"{item['last']:+.4f}",
                    f"{int(item.up)} / {int(item.down)}",
                )
            )
        docs.append(row("七项合计", summary.loc[cols, "diff"].values, "—", "—"))
        docs += [
            "",
            "标为“其中”的两行细分换股整体，七项合计不重复加这两行。同步换入从保留换股触发的原股卖单、强制新单落空开始比较。",
            "",
            "| 年度 | 快侧 4 日 | 慢侧 7 日 | 延长 | 保护 | 分批 | 换股 | 调拨 | 合计对数差 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        f = a[(a.metric == "log") & (a.year > 0)].pivot(
            index="year", columns="rule", values="average"
        )
        for y, x in f.iterrows():
            v = [x[k] for k in list(NAMES)[:7]]
            docs.append(
                f"| {int(y)} | " + " | ".join(f"{c:+.4f}" for c in [*v, sum(v)]) + " |"
            )
        diff = summary.at["log", "diff"]
        np.testing.assert_allclose(entries["diff"].sum(), diff, atol=1e-8)
        docs += [
            "",
            "按同一买日和股票配对，双方实际在账的对数贡献差绝对值最大的 6 组如下。缺席的一方贡献记为 0。这里没有剔除交易，删除交易要重新下单重算。",
            "",
            "| 买入日 | 股票 | 双 K 四日 | L35 | 差额 |",
            "|---|---|---:|---:|---:|",
        ]
        for x in entries.loc[entries["diff"].abs().nlargest(6).index].itertuples():
            docs.append(
                f"| {stamp(x.buy)} | {x.简称} | {x.base:+.5f} | {x.final:+.5f} | {x.diff:+.5f} |"
            )
        docs += [""]
    z = (
        get("bridge", "effects")
        .query("year==0 and metric=='log'")
        .set_index(["origin", "mode", "rule"])
    )
    docs += [
        "## 3　更换历史段及成交假设",
        "",
        "下表逐项取所有加入顺序的平均对数贡献。direct 仅撤早期竞价代理。第 2 节的严格估价还需通过第二份本地缓存的量价公式。",
        "",
        "| 背景 | 快侧 4 日 | 慢侧 7 日 | 延长 | 保护 | 分批 | 换股 | 调拨 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for d, m, name in [
        (20110101, "matched", "2011 至 2016"),
        (20170101, "matched", "2017 至 2022"),
        (20250116, "matched", "直接竞价段重启"),
        (20230410, "matched", "主估价"),
        (20230410, "direct", "direct"),
        (20230410, "late", "全部延卖"),
        (20230410, "joint", "联合"),
        (20230410, "joint_late", "联合加延卖"),
        (20230410, "hard", "五分钟且无开盘改善"),
    ]:
        docs.append(
            "| "
            + name
            + " | "
            + " | ".join(f"{z.loc[(d, m, c), 'average']:+.4f}" for c in list(NAMES)[:7])
            + " |"
        )
    docs += [
        "",
        "## 4　换入何时有用",
        "",
        "以下固定 L35 原股卖法，每次只允许这一笔同步买单失效。原路径减取消路径，正代表该笔同步买单获得更高期末净值。各次相互影响，不能把这些单次差值加在一起。最后一列对所有六个开关按不同加入顺序平分交互作用，加总等于全开相对全关的差。",
        "",
        "| 买单日 | 证券 | 单独落空后收益 | 原路径减落空路径 | 此信号本身 | 此后信号 | 分摊后贡献 |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    scores = get("followthrough", "dates").query("tag=='L35'").set_index("buy")
    events = get("followthrough", "events").query("tag=='L35' and kind=='cancel_buy'")
    for x in events.itertuples():
        docs.append(
            f"| {stamp(x.day)} | {display(x.symbol, x.signal)} | {pct(x.gain, True)} | {x.diff:+.5f} | {x.new:+.5f} | {x.later:+.5f} | {scores.at[x.day, 'average']:+.5f} |"
        )
    docs += [
        "",
        "“此信号本身”和“此后信号”均为对数贡献差。更早在仓股票也可能因组合净值分母变化而产生小项。分摊结果依赖所选择的两个端点及改动分组，用于解释这次历史复盘，不代表因果证明。",
        "",
        "[分股票和信号的全表](attribution.csv)以 bridge 表示原估价、stability 表示严格估价。base 为双 K 四日，final 为 L35，diff 为二者差额。fast 到 budget 的七项按上表顺序。sale、entry 是 rotate 的分项。详见[逐次换股](SWITCHES.md)和[量价复查](AUCTION.md)。",
        "",
    ]
    return {
        "ATTRIBUTION.md": "\n".join(docs)
        .replace("-0.0000 |", "0.0000 |")
        .replace("+0.0000 |", "0.0000 |")
        .encode(),
        "attribution.csv": export(pd.concat(all_entries, ignore_index=True)),
    }


def resilience():
    z = get("neighbors", "intervals")
    b = get("stability", "fixed")
    c = index(b, "source", "against", "group")
    left = ("H10", "T30", "U80", "C25", "L30", "L35", "L35_part", "L35_U", "L35_hold")
    scores = index(z[z.against == "level"], "source", "group", "metric")
    docs = [
        "# 不依赖精确设定能否保住优势",
        "",
        NAV,
        "",
        "与[原估价](ANNUAL.md)并列，更侧重[严格估价](AUCTION.md)和其联合延卖压力。原有对照、候选和首名全部冻结，未从扰动样本中选新规则。",
        "",
        "每条策略使用同样的 4,096 组偏移量，整段期间保持不变。两侧通常持有期、允许续期各取 −1、0、+1 日。两侧领涨和突破买价、卖出提价、换入折让各取 −10、−5、0、5、10 基点。换入质量、相对优势、续持门、市况门和分级卖出质量各取 −5、−1、0、1、5 分。每项独立等概率抽取，仅对原来启用的机制生效。突破折让与换入附加折让最低为 0，慢侧分批固定的提前规则不动。单次相邻误差不是成交概率。",
        "",
    ]

    def central(k):
        def q(axis):
            return scores.loc[k, "strict", axis, "gain"]

        m = q("all")
        return [pct(q(x)["median"], True) for x in ("times", "quotes", "scores")] + [
            pct(m.p05, True),
            pct(m["median"], True),
            pct(m.p95, True),
            pct(scores.loc[(k, "strict", "all", "dd"), "p95"]),
        ]

    block(
        docs,
        "1　变动后累计收益的分布",
        "前三列只变一组，后三类分位一起变动。最后一列为所有参数同时扰动的 95% 分位回撤。",
        [
            "期限中位",
            "报价中位",
            "评分中位",
            "全部 p05",
            "全部中位",
            "全部 p95",
            "回撤 p95",
        ],
        central,
        left,
    )

    def compare(k):
        t = c.loc[k, "strict", "KK4", "all"]
        return [
            pct(c.loc[(k, "strict", name, "all"), "gain"]) for name in ("v4", "K15W")
        ] + [pct(t.gain), pct(t.win), pct(t.safer), pct(t.sharpe), pct(t.three)]

    block(
        docs,
        "2　只动左边方案，右边对照固定",
        "每格列出 4,096 组扰动中严格胜出的比例。后五列均与双 K 四日固定参数比较。“至少三项”指收益、胜率、回撤和夏普至少三项严格领先，仅供扫描。",
        [
            "收益胜 v4",
            "收益胜 K15W",
            "收益胜双 K",
            "胜率更高",
            "回撤更小",
            "夏普更高",
            "至少三项",
        ],
        compare,
        left,
    )
    docs += [
        "## 3　同一 L35，换一种比较会怎样",
        "",
        "同时扰动对照会损伤其原来最强的持有期。以下对比固定对照和双方接受同一组扰动，结果都应披露。",
        "",
        "| 背景 | 对照 | 固定对照时收益胜 | 两边都动时收益胜 | 固定时回撤小 | 两边都动时回撤小 |",
        "|---|---|---:|---:|---:|---:|",
    ]
    paired = index(
        z[(z.tag == "L35") & (z.group == "all")], "source", "against", "metric"
    )
    for mode, desc in (
        ("main", "主估价"),
        ("strict", "严格"),
        ("strict_late", "严格联合延卖"),
    ):
        for k in ("v4", "K15W", "KK4", "L35_hold"):
            f = c.loc["L35", mode, k, "all"]
            v = paired.loc[("L35", mode, k, "gain"), "up"]
            u = paired.loc[("L35", mode, k, "dd"), "down"]
            docs.append(
                f"| {desc} | {LABELS[k]} | {pct(f.gain)} | {pct(v)} | {pct(f.safer)} | {pct(u)} |"
            )
    docs += [""]
    pairs = get("credible", "pairs").query("mode=='matched'")
    d = index(pairs, "against")

    def window(k):
        return [
            f"{int(x.win)} / {int(x.gain)} / {int(x.safer)} / {int(x.sharpe)}"
            for x in [d.loc[k, y] for y in CORE[:6]]
        ]

    block(
        docs,
        "4　严格估价下换起点",
        "每月开一条空账，保留 242 个交易日。每格为 33 个重叠窗口内胜率更高、收益更高、收盘回撤更小、夏普更高的次数。",
        [LABELS[y] for y in CORE[:6]],
        window,
        CORE[6:],
    )
    d1 = get("credible", "single")
    d2 = index(get("credible", "omit"), "kind")
    d3 = get("credible", "reject")
    d3 = index(d3[(d3.rate == 10) & d3.reference.isna()], "metric")

    def miss(k):
        a = d1[d1.tag == k]
        return (
            [both(d2.loc[k, h]) for h in ("top3", "old_top3")]
            + [pct(a[a.kind == m].dd.max()) for m in ("miss", "sell_all")]
            + [
                pct(d3.loc[(k, "gain"), "median"], True),
                pct(d3.loc[(k, "dd"), "median"]),
                pct(d3.loc[(k, "dd"), "p95"]),
            ]
        )

    block(
        docs,
        "5　严格估价下重新干预成交",
        "前两列按累计收益 / 最大收盘回撤排列。分别取消自身前三名正贡献买入日及六个对照前三的并集。其后是任何单日全部买单或卖单落空的最大回撤。最后三列为每天独立设定 10% 双向中断的 2,048 次模拟。",
        [
            "去自身前三",
            "去对照并集",
            "单日拒买",
            "单日拒卖",
            "随机收益中位",
            "随机回撤中位",
            "随机回撤 p95",
        ],
        miss,
    )
    docs += [
        "## 6　严格估价下错失晋控煤业",
        "",
        "2023-08-29 的买单若落空，8 月 30 日有资金承接另一股票。下表保留两种状态及后续交易。组合并非简单损失一笔利润。",
        "",
        "| 路径 | 买入日 | 名称 | 卖出日 | 买款占前净值 | 个股合并收益 |",
        "|---|---|---|---|---:|---:|",
    ]
    deals = get("stability", "deals")
    for x in deals.query("tag=='L35' and trial=='buy'").itertuples():
        docs.append(
            f"| {'拒买后' if x.lost else '原策略'} | {stamp(x.buy)} | {x.name} | {stamp(x.sell)} | {pct(x.fraction)} | {pct(x.ret, True)} |"
        )
    docs += [
        "",
        "[案例逐笔](case_trades.csv)中 buy 指拒买晋控煤业，sell 指阻断 2023-08-28 卖出，oct 指 2024-10-23 拒买，feb 与 aug 分别阻断 2025-02-18 和 2025-08-19 快侧同步买入。lost 为 True 时执行干预，为 False 时沿用原方案。严格估价下某些日期本来就没有该方向的委托，两条路径可能一致。",
        "",
        "[固定对照统计](fixed.csv)按小数记录。main 为主估价，strict 为严格估价，strict_late 为严格联合延卖。不同参数扰动可能产出完全相同的订单，所有数值均来自同一段历史。",
        "",
    ]
    return {
        "ROBUSTNESS.md": "\n".join(docs).encode(),
        "case_trades.csv": export(deals),
        "fixed.csv": export(b),
    }


def make():
    return {**proofs(), **allocations(), **resilience()}


if __name__ == "__main__":
    files = make()
    if any((ROOT / k).exists() for k in files):
        raise FileExistsError("不能覆盖已有附表")
    for k, v in files.items():
        with (ROOT / k).open("xb") as h:
            h.write(v)
