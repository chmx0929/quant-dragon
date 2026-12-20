"""补齐资金倾斜边界、同日漏单及严格估价下的年度和逐笔数据。"""

from __future__ import annotations

from functools import lru_cache

import pandas as pd

from . import publication as pub
from .publication import ROOT, export, pct
from .storage import get
from .supplement import triple

NAMES = {**pub.LABELS, "L45": "L45 偏离 45 点", "L45_U": "L45_U 评分高点"}
EXTRA = ("L45", "L45_U")
KEYS = (*pub.CORE[:6], "L35_hold", "L35", "L35_part", "L35_U", "L45", "L45_U")


@lru_cache(None)
def book(kind):
    extra = get("boundary", kind)
    main = pub.chosen(kind).copy()
    if "mode" in main:
        main = main.drop(columns="mode")
    main["source"] = "main"
    ans = pd.concat(
        [main, extra[extra.source.isin(["main", "strict"])]], ignore_index=True
    )
    if "mode" in ans:
        ans = ans.drop(columns="mode")
    assert set(ans.tag) <= set(NAMES)
    if kind != "switches":
        for s in ("main", "strict"):
            assert set(ans[ans.source == s].tag) == set(NAMES)
    return ans


def boundary():
    p = get("boundary", "peaks").set_index(["section", "by"])
    table = book("annual").set_index(["tag", "source", "year"])
    assert table.index.is_unique and len(table) == 10 * len(NAMES)
    outcome = get("allocation", "curve").set_index(["tag", "source"])
    miss = get("allocation", "miss").set_index(["tag", "source", "intervention"])
    docs = [
        "# 调拨范围的两端与相同漏单日历",
        "",
        "[结论](README.md) · [交易逻辑](APPROACH.md) · [主段逐年](ANNUAL.md) · [严格估价](AUCTION.md) · [历史限制](../../docs/A21337_VALIDATION.md)",
        "",
        "本页补足追加渐变调拨试验的高点。主段从 2023-04-10 至 2026-12-04。所有高点都看过全段，均不扣成本、税费和容量，未模拟整手。完整时间重选与集中度见[搜索范围](SEARCH.md)。",
        "",
        "## 1　范围变化后谁最高",
        "",
        "| 参数范围 | 目标 | 目标值 | 胜率 | 累计收益 | 最大收盘回撤 | 夏普 |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for section, name in [
        ("earlier", "渐变调拨之前"),
        ("gradient", "追加的 3,894 个位置"),
    ]:
        for typ, desc in [
            ("gain", "累计收益"),
            ("main", "主估价综合分"),
            ("sr", "夏普"),
        ]:
            x = p.loc[section, typ]
            level = pct(x.best, True) if typ == "gain" else f"{x.best:.6f}"
            docs.append(
                f"| {name} | {desc} | {level} | {pct(x.win)} | {pct(x.gain, True)} | {pct(x.dd)} | {x.sharpe:.3f} |"
            )
    docs += [
        "",
        "原范围的 MaxGain、MaxScore、MaxSR 仍按原参数保留。累计收益和夏普的最高点没有变化。主估价综合分高点由 MaxScore 变为 L45_U。它把 L35_U 调拨最大倾斜从 35 加到 45 个百分点。L45 相对 L35 也只改这一项。L45 与 L45_U 在两侧全空并且有新单时，快侧可由 5% 到 95%，这是本金配比，不是每次股票买款。这里是已经测过的资金网格内的位置，未增加寻参总数。",
        "",
        "## 2　两项补充方案与原代表的年度比较",
        "",
        "数字为胜率 / 期间累计收益 / 最大收盘回撤。严格估价沿用[竞价复核](AUCTION.md)。表内及[全部明细](paired_annual.csv)的 main 为原估价、strict 为量价校验后另撤早期代理。",
        "",
        "| 年度 | 方案 | 原估价 | 严格估价 | 严格估价胜笔/平仓 | 严格估价夏普 |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for year in (0, 2023, 2024, 2025, 2026):
        for k in ("KK4", "L35", "L35_U", "L45", "L45_U"):
            main = table.loc[k, "main", year]
            strict = table.loc[k, "strict", year]
            docs.append(
                f"| {year or '主段'} | {NAMES[k]} | {triple(main)} | {triple(strict)} | {int(strict.w)}/{int(strict.n)} | {strict.sharpe:.3f} |"
            )
    docs += [
        "",
        "## 3　只变倾斜，不改买卖点",
        "",
        "L 为 H10 买卖，L_U 为 U80 买卖。数字表示本金最大偏离各半的百分点。活跃窗口为 10 日，调拨市场分半宽为 40。各段独立开账，下面各栏是累计收益。近段为 2025-01-16 重开。严格联合延卖叠加分钟要求、开盘不利一分与首次卖出晚一天。",
        "",
        "| 方案 | 2011 至 2016 | 2017 至 2022 | 主估价 | 严格估价 | 近段严格 | 严格联合延卖 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for k in outcome.index.get_level_values(0).unique():
        docs.append(
            f"| {k} | "
            + " | ".join(
                pct(outcome.loc[(k, s), "gain"], True)
                for s in ("early", "past", "main", "strict", "recent", "strict_late")
            )
            + " |"
        )
    docs += [
        "",
        "在主段内，把本金更多交给被选中的一侧有利，早期两段没有复现。严格估价下的两组高点也依赖几个大幅盈利和连续交易。L45_U 的同步买入只有 2024 年 2 月与 2025 年 8 月两次，后一次质量分只高过门槛约 0.67。这些差异是解释高点脆弱性的证据。",
        "",
        "| 方案 | 严格估价收益 | 8 月中兴同步买单取消 | 全部同步买单落空 | 严格最大一笔 / 前三 | 最大调拨段贡献 / 全部调拨贡献 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    active = get("boundary", "summary").query("source=='strict'").set_index("tag")
    trans = get("allocation", "transfer").query("source=='strict'")
    for k in ("L35", "L35_U", "L45", "L45_U"):
        x = active.loc[k]
        on = trans[trans.tag == k]["log"]
        off = miss.loc[(k, "strict", "remove_all"), "gain"]
        part = miss.loc[(k, "strict", "20250819"), "gain"]
        docs.append(
            f"| {k} | {pct(x.gain, True)} | {pct(part, True)} | {pct(off, True)} | {pct(x.top1)} / {pct(x.top3)} | {on.max():+.4f} / {on.sum():+.4f} |"
        )
    docs += [
        "",
        "最大调拨段是与本金各半相比，从一次调拨收盘到下一次调拨收盘的最大对数增量。各段相加为总调拨增量。取消同步买单仍保留原仓卖出指令。",
        "",
    ]
    return docs


def tails(docs):
    buy = get("tail", "buy").query("missed==3").set_index("tag")
    sell = get("tail", "sell").set_index(["tag", "kind"])
    n = int(buy["count"].iloc[0])
    m = int(sell["n"].sum())
    docs += [
        "## 4　严格估价，错过三次的最坏后果",
        "",
        f"134 个有候选的早晨中，任意取消 3 天的所有买单，每方案 {n:,} 种组合。每次从头重放，允许释放占用、新增交易和持仓错位。最小收益与最大回撤可以来自不同组合。另按每次干预后的路径枚举真正有卖款的日子，检验 1 至 3 次卖不出和一买一卖受阻，12 个方案合计 {m:,} 条。这里的数字没有频率预测含义。",
        "",
        "| 方案 | 错买三天最低收益 | 错买三天最大回撤 | 错买三天回撤 p95 | 拒卖一天回撤 | 拒卖三天回撤 | 一买一卖回撤 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for k in KEYS:
        x = buy.loc[k]
        d = [pct(x.min_gain, True), pct(x.dd), pct(x.dd_p95)] + [
            pct(sell.loc[(k, t), "dd_max"]) for t in ("sell1", "sell3", "mixed")
        ]
        docs.append(f"| {NAMES[k]} | " + " | ".join(d) + " |")
    docs += [
        "",
        "## 5　在完全相同的三天中断下比较",
        "",
        "以下只把三天都限制在双方原来买成的日期交集，先在无干预账户上找交集。真正改变第一次之后，下一天未必还有订单。若同为零或指标相同不算胜。相同的数十只股票反复出现在不同组合中，不能把这些组合视为新增独立样本。",
        "",
        "| 方案 | 对照 | 共同三天组合 | 收益更高 | 胜率更高 | 回撤更小 | 夏普更高 |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    v = get("tail", "pairs")
    z = v[(v.days == 3) & (v.group == "shared")].set_index(["tag", "against"])
    for k in ("L35", "L35_part", "L35_U", "L45", "L45_U"):
        for other in ("v4", "K15W", "KK4", "L35_hold"):
            x = z.loc[k, other]
            docs.append(
                f"| {k} | {NAMES[other]} | {int(x.n):,} | {pct(x.gain)} | {pct(x.win)} | {pct(x.safer)} | {pct(x.sharpe)} |"
            )
    docs += [
        "",
        "更多结果见[共同日历配对](results/tail/pairs.csv)、[每个账户的错买最坏日期](results/tail/buy.csv)、[可达的延卖损失](results/tail/sell.csv)和[成交校验](results/tail/proof.csv)。原估价的错单风险与这里的严格估价不同，见[主段风险表](RISK_TABLES.md)。",
        "",
        "[严格估价净值](strict_nav.csv) · [严格估价逐笔](strict_trades.csv) · [两项补充高点与原方案的逐年表](paired_annual.csv) · [复核参数](TAIL_NOTE.md)",
        "",
    ]
    return docs


def make():
    doc = tails(boundary())
    a = book("annual")
    y = a.copy()
    y.insert(1, "方案", a.tag.map(NAMES))
    daily = book("nav")
    nav = daily[daily.source == "strict"].pivot(
        index="day", columns="tag", values="nav"
    )[list(NAMES)]
    assert nav.notna().all().all() and len(nav) == 887
    deals = book("deals")
    d = deals[deals.source == "strict"].copy()
    d.insert(1, "方案", d.tag.map(NAMES))
    d.insert(2, "简称", [pub.display(v.symbol, v.signal) for v in d.itertuples()])
    sel = "tag 方案 source year first last w n win gain cumulative dd peak trough recovered sharpe vol mean_gross max_gross worst".split()
    return {
        "BOUNDARY.md": "\n".join(doc).encode(),
        "paired_annual.csv": export(y[sel]),
        "strict_nav.csv": export(nav.reset_index()),
        "strict_trades.csv": export(d),
    }


if __name__ == "__main__":
    files = make()
    if any((ROOT / k).is_file() for k in files):
        raise FileExistsError("不能覆盖已经生成的材料")
    for k, v in files.items():
        with (ROOT / k).open("xb") as fd:
            fd.write(v)
