"""从各阶段冻结的完整重放表生成风险附表。各类压力都保留原有选股和现金时序。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import graded
from . import publication as pub
from .publication import CORE, LABELS, pct
from .storage import get

SCENARIO = {
    "matched": "主估价，允许早期代理竞价",
    "direct": "2025-01-16 前不给开盘优惠，保留严格穿价",
    "adverse": "所有委托取消开盘价格改善",
    "onecent": "严格穿价后再要求多穿一分",
    "floor": "开盘跌停且常规开盘卖出状态不通过时不接受当日打开",
    "tick": "有开盘依据时朝不利方向一分，受限价与日高低约束",
    "three": "非开盘至少三分钟穿价，分钟缺失不额外否决",
    "five": "非开盘至少五分钟穿价，分钟缺失不额外否决",
    "eight": "非开盘至少八分钟穿价，分钟缺失不额外否决",
    "fiveKnown": "非开盘至少五分钟穿价，分钟缺失否决",
    "directFive": "direct 加 five，分钟缺失不额外否决",
    "direct_late": "direct 加所有卖出晚一天",
    "five_late": "five 加所有卖出晚一天",
    "joint": "direct 加 fiveKnown 加 tick",
    "late": "所有卖出晚一天",
    "joint_late": "joint 加所有卖出晚一天",
    "hard": "所有成交至少五分钟穿价，取消开盘优惠",
    "hard_late": "hard 加所有卖出晚一天",
    "onlyOpen": "只认支持的开盘穿价，含代理",
    "strictOpen": "只认后期直接竞价穿价，早期空仓",
    "case": "取消有案件类标题预警的买单",
    "review": "取消有案件或核查类标题预警的买单",
    "unlock": "取消有解禁类标题预警的买单",
    "headlines": "取消三类标题预警买单",
    "swap_miss": "所有同步换入落空，旧股卖单仍然有效",
    "every_sell": "所有卖出份额首报日均落空",
    "new_sell": "同步换入股卖出份额首报日落空",
    "first_slice": "拆分时第一份的首报卖单落空",
    "residue": "第二份及未拆份的首报卖单落空",
    "left_buy": "整段不接受左侧买单，不转拨",
    "right_buy": "整段不接受右侧买单，不转拨",
    "half_buy": "所有买单只成交一半",
    "half_sell": "每份卖单首次可成交只卖一半，余量延卖",
    "half_joint": "joint 下买入与每份卖单首次可成交均只成交一半",
}
for key in ("direct", "joint", "joint_late", "hard", "hard_late"):
    SCENARIO["headlines_" + key] = f"{key} 下取消三类标题预警买单"
for n in (25, 50, 75):
    SCENARIO[f"fill_{n}"] = f"买入与每份卖单首次可成交均只成交 {n}%"


def stack(groups, table):
    a = pd.concat([get(k, table) for k in groups.split()], ignore_index=True)
    return a[a.tag.isin(CORE)].copy()


def index(df, *keys):
    x = df.set_index(["tag", *keys])
    assert x.index.is_unique, x[x.index.duplicated()].head()
    return x


def eras():
    a = stack("history further", "history")
    a = a[
        (a.year == 0)
        & (a["mode"] == "matched")
        & (
            ((a.kind == "ended") & a.origin.isin([20110101, 20170101]))
            | ((a.kind == "fresh") & (a.origin == 20250116))
        )
    ]
    keys = ["tag", "origin", "gain", "win", "n", "dd", "sharpe", "vol"]
    groups = [a[keys]]
    c = get("capital", "grid")
    for k, (t, (v, d, b)) in graded.NAMES.items():
        z = c[
            (c.tag == t)
            & (c["mode"] == "matched")
            & (c.view == v)
            & (c.width == d)
            & (c.power == b)
        ]
        assert len(z) == 4
        groups.append(z[z.origin != 20230410].assign(tag=k)[keys])
    era = pd.concat(groups, ignore_index=True)
    assert len(era) == len(CORE) * 3
    return era


def probability():
    y = get("uncertainty", "reject")
    x = y[
        (y.kind == "both")
        & (y.span == 1)
        & (y["mode"] == "matched")
        & (y.rate == 10)
        & (y.reference.isna())
    ]
    z = get("graded", "reject")
    z = z[z.reference.isna() & z.tag.isin(graded.NAMES)]
    r = pd.concat([x[x.tag.isin(CORE)], z], ignore_index=True)
    assert (r.n == 2048).all()
    return index(r, "metric")


def block(out, title, desc, heads, rows, keys=CORE):
    out.extend(
        [
            f"## {title}",
            "",
            desc,
            "",
            "| 方案 | " + " | ".join(heads) + " |",
            "|---|" + "---:|" * len(heads),
        ]
    )
    for k in keys:
        values = list(rows(k))
        assert len(values) == len(heads)
        out.append(f"| {LABELS[k]} | " + " | ".join(map(str, values)) + " |")
    out.append("")


def both(row):
    return f"{pct(row.gain, True)} / {pct(row.dd)}"


def triple(row):
    return f"{pct(row.win)} / {both(row)}"


def make():
    scenarios = pub.combined("scenarios")
    sc = scenarios[scenarios.tag.isin(LABELS)].copy()
    assert set(sc["mode"]) == set(SCENARIO)
    assert len(sc) == len(LABELS) * len(SCENARIO)
    sc.insert(1, "方案", sc.tag.map(LABELS))
    sc.insert(2, "情形", sc["mode"].map(SCENARIO))
    s = index(sc, "mode")
    a = index(pub.chosen("annual"), "year")
    activity = index(pub.chosen("activity"))
    intra = index(pub.chosen("intraday"))
    risk = stack("history further graded frontier", "risk")
    risk = index(risk[risk["mode"] == "matched"], "risk")
    q = eras()
    era = index(q, "origin")
    pairs = stack("history further graded", "pairs").drop_duplicates()
    pairs = index(
        pairs[(pairs.origin == 20230410) & (pairs["mode"] == "matched")], "against"
    )
    o = index(stack("effects challenge graded", "omit"), "kind")
    b = stack("collision extra_loss failures", "envelope")
    b = b[b.missed == 3]
    for k, f in b.groupby("tag"):
        assert (
            f.min_gain.max() - f.min_gain.min() < 1e-9
            and f.dd.max() - f.dd.min() < 1e-9
        ), k
    b = index(b.drop_duplicates("tag"))
    failure = index(get("failures", "summary"), "kind")
    z = probability()
    r = [
        "# 收益、风险与成交假设复核",
        "",
        "[结论](README.md) · [主段逐年](ANNUAL.md) · [换股记录](SWITCHES.md) · [可靠性解读](RELIABILITY.md) · [全部成交假设](pressure.csv) · [历史限制](../../docs/A21337_VALIDATION.md)",
        "",
        "默认以 2023-04-10 至 2026-12-04 空仓开账，不计交易成本、容量、整手与本金约束。各个交易情形均从期初重放账户。两项一格按累计收益 / 最大收盘回撤排列。三项一格按胜率 / 累计收益 / 最大收盘回撤排列。百分数与夏普四舍五入显示。表内均为历史模拟。",
        "",
    ]

    def rr(k):
        raw = risk.loc[k, "raw"]
        fixed = risk.loc[k, "same15"]
        live = risk.loc[k, "15_242"]
        np.testing.assert_allclose(
            [raw.gain, raw.dd, raw.sharpe],
            a.loc[(k, 0), ["gain", "dd", "sharpe"]].to_numpy(dtype=float),
            rtol=1e-8,
        )
        return [
            pct(a.loc[(k, 0), "mean_gross"]),
            pct(raw.vol),
            f"{raw.sharpe:.3f}",
            f"{raw.sortino:.2f}",
            both(fixed),
            both(live),
            pct(live.vol),
            f"{live.sharpe:.3f}",
        ]

    block(
        r,
        "1　单位风险与可执行的现金留存",
        "夏普与索提诺使用含空仓日的每日收益。等波动把实际全段波动归一到 15%，只作事后比较。动态留现仅在两侧全空收盘后生效，按原账户过去 242 日的年化波动，把可用比例调至 15% 除以该波动，最多 100%。不足 121 日不留现。有仓期间冻结预留现金。仍按不计整手、费用估算。",
        [
            "日均仓位",
            "年化波动",
            "夏普",
            "索提诺",
            "事后等波动",
            "动态留现",
            "留现后波动",
            "留现后夏普",
        ],
        rr,
    )
    block(
        r,
        "2　不同市场阶段重新开账",
        "三段独立起步，市况和排名允许使用当时已有历史，仓位和十二笔记录从空开始。前两段仅用于检验跨期脆弱性，行情覆盖较弱。第三段始于本地直接竞价证据分界日，与主段重叠。见[分段数据](eras.csv)。",
        ["2011 至 2016", "2017 至 2022", "2025-01-16 至 2026-12-04"],
        lambda k: [triple(era.loc[k, d]) for d in (20110101, 20170101, 20250116)],
    )

    def wins(k):
        t = pairs.loc[k]
        assert (t.windows == 33).all()
        return [
            f"{int(d.win)} / {int(d.gain)} / {int(d.safer)} / {int(d.sharpe)}"
            for d in [t.loc[n] for n in CORE[:6]]
        ]

    block(
        r,
        "3　滚动起点的严格胜出次数",
        "每月首个可用交易日起重开 242 个交易日，共 33 个重叠窗口。每格依次为左侧方案胜率更高、收益更高、回撤更小、夏普更高的窗口数。相同不计。窗口高度重叠。",
        [LABELS[n] for n in CORE[:6]],
        wins,
        CORE[6:],
    )

    def places(k):
        d = activity.loc[k]
        return [
            f"{int(d.bought)}/{int(d.buy)}",
            f"{int(d.unfilled)}/{int(d.sales)}",
            f"{int(d.direct)} / {int(d.proxy)} / {int(d.nonopening)}",
            int(d.split),
            f"{int(d.filled_swaps)}/{int(d.swaps)}",
            f"{int(d.renewed)} / {int(d.extensions)}",
            pct(d.max_tied),
        ]

    block(
        r,
        "4　成交依据和占用",
        "按各账户买单及卖出份额分别记。三种成交依据依次为后期直接竞价、早期竞价代理、其他严格穿价。分批只计跨日实际收到多笔卖款的账户持仓。最高占用为收盘股票市值加下一交易日冻结买款除以总净值。",
        [
            "买成/委托",
            "卖出未成/申报",
            "直接 / 代理 / 穿价",
            "分批",
            "换入成/报",
            "续持笔 / 夜",
            "最高占用",
        ],
        places,
    )

    def marks(k):
        x = intra.loc[k]
        return [
            pct(x.close_dd),
            pct(x.minute_dd),
            pct(x.worst_dd),
            pub.stamp(x.worst_day),
            int(x.no_minute),
            pct(x.floor_loss),
        ]

    block(
        r,
        "5　盘中风险",
        "按照各笔实际模拟成交日和分钟行情重估。分钟不利顺序放大了买卖时点、同分钟先后与不同股票高低点同时发生的风险，不是可成交的收益曲线。跌停估损把昨日收盘持仓按当日跌停价计，视为当天未卖且新买未成，列最差单日损失。",
        ["收盘回撤", "分钟回撤", "不利顺序", "不利日期", "缺分钟", "跌停估损"],
        marks,
    )
    block(
        r,
        "6　成交要求收紧后的完整账户",
        "direct 放弃早期竞价价差。joint 同时要求非竞价至少五分钟严格穿价、缺失时拒绝，直接竞价按不利一分估价。延卖推迟每份首次申报一日。hard 不给开盘改善，所有成交都需至少五分钟穿价。每格按胜率 / 累计收益 / 回撤排列。",
        ["direct", "joint", "joint 加延卖", "hard"],
        lambda k: [
            triple(s.loc[k, t]) for t in ("direct", "joint", "joint_late", "hard")
        ],
    )
    block(
        r,
        "7　公告排除、部分成交和无换入",
        "预警是将 15 个有特定标题的买入日一概取消的宽口径压力。买入半额未成部分作废，卖出半额余量顺延。关闭换入仍执行原股卖出。",
        ["标题预警跳买", "只买半额", "首次只卖半额", "两边半额", "同步新单落空"],
        lambda k: [
            both(s.loc[k, t])
            for t in ("headlines", "half_buy", "half_sell", "fill_50", "swap_miss")
        ],
    )

    def reliance(k):
        x = s.loc[k, "matched"]
        return [
            pct(x.top1),
            pct(x.top3),
            pct(x.t6),
            pct(x.peak_age),
            both(o.loc[k, "top3"]),
            both(o.loc[k, "old_top3"]),
            both(o.loc[k, "top10"]),
        ]

    assert o.xs("old_top3", level="kind").buy.nunique() == 1
    block(
        r,
        "8　对几笔交易和持有天数的依赖",
        "前一、前三为合并个股正贡献最大的交易占全段净对数收益的比例。第六日及最高单日是领涨在该持有序号首次触发卖出的权重占比，按入场金额占前净值乘对应卖出份额计算。分别禁止自己前三、六个老方案各前三并集（5 天）、自己前十的买入日，然后重走全程。",
        [
            "前一",
            "前三",
            "第六日",
            "最高单日",
            "去自身前三",
            "去共同五天",
            "去自身前十",
        ],
        reliance,
    )

    def losses(k):
        return [pct(b.loc[k, "min_gain"], True), pct(b.loc[k, "dd"])] + [
            pct(failure.loc[(k, t), "dd_max"])
            for t in ("sell1", "sell2", "sell3", "mixed")
        ]

    block(
        r,
        "9　错过成交的最坏情形",
        "在 134 个候选次晨中穷举任意 3 个整天不能买的组合。卖出按真实可达的回款日递归，失败后新增的回款日也在下一轮内。混合为一次不能买、一次不能卖。每项只干预对应方向，所有后续计划重算。最低收益与最大回撤可来自不同路径。",
        [
            "错买三天最低收益",
            "错买三天最大回撤",
            "拒卖一天回撤",
            "两天回撤",
            "三天回撤",
            "混合回撤",
        ],
        losses,
    )

    def stress(k):
        return (
            [pct(z.loc[(k, "gain"), j], True) for j in ("p05", "median", "p95")]
            + [pct(z.loc[(k, "dd"), j]) for j in ("median", "p95")]
            + [f"{z.loc[(k, 'sharpe'), 'median']:.3f}"]
        )

    block(
        r,
        "10　相同随机中断下的模拟",
        "每个交易日给定 10% 的双向中断概率，所有方案共用 2,048 条日历，p05 和 p95 分别是 5% 分位和 95% 分位。该概率是人为压力，不能推算真实未成交率。",
        ["收益 p05", "收益中位", "收益 p95", "回撤中位", "回撤 p95", "夏普中位"],
        stress,
    )
    r += [
        "[压力明细](pressure.csv)含 23 个方案各 42 种情形。gain、dd、win 为收益、收盘回撤、合并胜率的小数值，n 为平仓数。switched、switch_buys 分别为同步换入计划与买成次数。early 为策略触发的提前离场份次，extended 为实际续持夜数。更多细节见[复算说明](REPRODUCE.md)。",
        "",
    ]
    return {
        "RISK_TABLES.md": "\n".join(r).encode(),
        "eras.csv": pub.export(q),
        "pressure.csv": pub.export(sc),
    }


if __name__ == "__main__":
    files = make()
    assert all(not (pub.ROOT / k).exists() for k in files)
    for k, v in files.items():
        with (pub.ROOT / k).open("xb") as h:
            h.write(v)
