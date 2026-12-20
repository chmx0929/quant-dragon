"""年报从归档直接生成。主表和跨年表都以初始资金 1、收盘逐日计值。"""

from __future__ import annotations

import pandas as pd

from . import basis as b
from .suite import table

NAMES = {
    "v4": "线上 v4",
    "S": "原 S",
    "D2": "D2",
    "W": "W",
    "A": "A",
    "Safety": "成交压力优选",
    "Original": "原均衡（含补充）",
    "K": "K 成交额单仓",
    "G": "G 跳空单仓",
    "K15W": "K15W 单仓",
    "GK": "去补充 G/K 各半",
    "WK": "W/K 各半",
    "W25": "W/K 25/75",
    "G30": "G/K 30/70",
    "Kpair": "双 K 各半",
    "H_Kpair": "双 K 防守各半",
    "H_G50": "G/K 防守各半",
    "Four_Kpair": "双 K 四日无额外防守",
    "Four_H_Kpair": "双 K 四日",
    "Four_GK": "G/K 四日无额外防守",
    "Four_H_G50": "G/K 四日",
    "WG": "W/G 各半",
    "balanced": "主网格综合",
    "diverse": "主网格分散",
    "peak_sr": "主网格夏普峰值",
    "peak_gain": "主网格收益峰值",
    "wide_balanced": "扩价综合",
    "size_peak_score": "仓位原始评分峰值",
    "size_peak_gain": "仓位网格收益峰值",
    "sep_peak_sr": "分支网格夏普峰值",
    "sep_deep": "深折让组合",
    "K30W": "K30W 单仓",
    "size_balanced": "仓位综合",
    "primary_pressure_all": "主仓压力对照",
    "exit_robust": "领涨卖点综合",
    "exit_unequal": "领涨不同期限",
    "exit_no_six": "两侧均排除 6 日中心",
    "exit_different": "卖点异门组合",
    "exit_peak_sr": "卖点夏普峰值",
    "R_absolute": "双 K 五日",
    "R_diverse": "G/K 五日",
    "rolling_balanced": "主网格顺序重选",
    "frozen_balanced": "主网格早期冻结",
    "roll_robust": "领涨卖点顺序重选",
    "R_walk_fixed": "固定配比顺序重选",
    "R_walk_absolute": "动态配比顺序重选",
    "F_walk_H_Kpair": "双 K 频次顺序重选",
    "F_walk_H_G50": "G/K 频次顺序重选",
    "HK": "K 加防守单仓",
    "HK15W": "K15W 加防守单仓",
    "DK25": "双 K 防守 25/75",
    "GK25": "G/K 防守 25/75",
    "DK75": "双 K 防守 75/25",
    "GK75": "G/K 防守 75/25",
}
FIXED = ("Four_H_Kpair", "Four_H_G50")
REF = "v4 S D2 W A Safety Original".split()
FOCUS = REF + "K G K15W GK WK H_Kpair H_G50".split() + list(FIXED)
BASE = (
    REF
    + "G K K15W GK WK WG W25 G30 Kpair H_Kpair H_G50 Four_Kpair Four_GK".split()
    + list(FIXED)
)
MAIN = (
    REF
    + "G K K15W HK HK15W GK WK WG W25 G30 Kpair H_Kpair H_G50 DK25 DK75 GK25 GK75 Four_Kpair Four_GK".split()
    + list(FIXED)
)
SEARCH = "balanced diverse peak_sr peak_gain wide_balanced size_peak_score size_peak_gain size_balanced K30W sep_peak_sr sep_deep primary_pressure_all exit_robust exit_unequal exit_no_six exit_different exit_peak_sr R_absolute R_diverse".split()
WALK = "rolling_balanced frozen_balanced roll_robust R_walk_fixed R_walk_absolute F_walk_H_Kpair F_walk_H_G50".split()


def gather():
    data = [
        table(k, s)
        for k, s in (
            ("annual", "accounts"),
            ("high_annual", "defensive"),
            ("exit_annual", "exits"),
            ("rot_annual", "rotation"),
        )
    ]
    part = table("final_solo", "challenge")
    data.append(part[part.tag.isin(["HK", "HK15W"])])
    z = table("cycle_rates", "attribution")
    for key, stem in zip(FIXED, ("DK", "GK"), strict=True):
        for policy, label in (("low", "25"), ("high", "75")):
            data.append(
                z[(z.tag == key) & (z.policy == policy)].assign(tag=stem + label)
            )
    frame = pd.concat(data, ignore_index=True)
    assert not frame.duplicated(["tag", "origin", "mode", "year"]).any()
    return frame[frame.tag.isin(NAMES)].copy()


def lookup(z, origin=b.G, mode="matched"):
    return (
        z[(z.origin == origin) & (z["mode"] == mode)]
        .set_index(["tag", "year"])
        .sort_index()
    )


def name(k):
    return "**" + NAMES[k] + "**" if k in FIXED else NAMES[k]


def cell(row):
    win = f"{row.win:.2%}" if row.n else "—"
    return f"{win} / {row.gain:+.2%} / {row.dd:.2%}"


def short(view, keys):
    rows = [
        "| 方案 | 2023 局部 | 2024 | 2025 | 2026 局部 | 全段 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for k in keys:
        rows.append(
            "| "
            + name(k)
            + " | "
            + " | ".join(cell(view.loc[k, y]) for y in (2023, 2024, 2025, 2026, 0))
            + " |"
        )
    return rows


def risk(view, keys):
    rows = [
        "| 方案 | 胜/平 | 胜率 | 累计收益 | 最大回撤 | 年化波动 | 夏普 | 索提诺 | 卡玛 | 日均持股市值占比 | 多股日 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for k in keys:
        x = view.loc[k, 0]
        rows.append(
            f"| {name(k)} | {x.w:.0f}/{x.n:.0f} | {x.win:.2%} | {x.gain:+.2%} | {x.dd:.2%} | {x.vol:.2%} | {x.sharpe:.3f} | {x.sortino:.3f} | {x.calmar:.2f} | {x.mean_gross:.2%} | {x.multi:.0f} |"
        )
    return rows


def details(view, keys):
    rows = [
        "| 方案与年度 | 胜/平 | 胜率 | 年内收益 | 自起点累计 | 年内最大回撤 | 谷底 | 年化波动 | 夏普 | 末持股数 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for k in keys:
        block = view.loc[k]
        for y, x in block.loc[[*sorted(set(block.index) - {0}), 0]].iterrows():
            label = str(y) if y else "全段"
            win = f"{x.win:.2%}" if x.n else "—"
            ratio = f"{x.sharpe:.3f}" if pd.notna(x.sharpe) else "—"
            rows.append(
                f"| {name(k)} · {label} | {x.w:.0f}/{x.n:.0f} | {win} | {x.gain:+.2%} | {x.cumulative:+.2%} | {x.dd:.2%} | {x.trough:.0f} | {x.vol:.2%} | {ratio} | {x.carry:.0f} |"
            )
    return rows


def render(z):
    g = lookup(z)
    rows = [
        "# 两个独立单仓的分年度核算",
        "",
        "[研究结论](README.md) · [资金和买卖规则](METHOD.md) · [压力和过拟合](EVIDENCE.md) · [历史复核与数据限制](../../docs/A21337_VALIDATION.md)",
        "",
        "主表以[沪深主板注册制首批上市日](https://www.sse.com.cn/aboutus/mediacenter/hotandd/c/c_20230404_5719112.shtml) 2023-04-10 空仓起算，至 2026-12-04，共 887 个交易日。首尾均为部分年度。仅为历史模拟，未计税费、规模、整手与容量。早期竞价含代理估价，首名及公告可得性有覆盖限制。各窗口重叠且历史已参与研究。",
        "",
        "每格从左到右为 **胜率 / 区间复合收益 / 最大收盘回撤**。年度收益以去年末净值为基准，全段按同一账户复利。斜线分隔三项百分数。年末不平仓，各年度以去年末净值重新计峰，全段回撤连续计峰。回撤用正的损失幅度表示。胜率按最后一份卖出年份统计，同日同股合并，未清计入净值。详细表另列各年末累计收益、胜笔与平仓数。",
        "",
        "## 固定规则、两个独立单仓与原均衡",
        "",
        *short(g, MAIN),
        "",
        "25/75 表示左侧与右侧的本金份额。双 K 的左侧为 K，右侧为 K15W。G/K 的左侧为 G。四日简称默认含 K 侧高板减半。原均衡左侧允许补充仓，去补充后为 G/K 各半。固定 25/75 和 75/25 为切换两端的归因对照。",
        "",
        "## 风险效率与交易数量",
        "",
        *risk(g, MAIN),
        "",
        "使用 242 个交易日、零无风险收益。夏普为日简单收益均值乘 242 再除以年化样本波动，索提诺使用日负收益均方根年化，卡玛为年化复合收益除以最大收盘回撤。多股日只统计收盘持有至少两只不同股票的交易日。",
        "",
        "## 其他搜索结果与顺序检验",
        "",
        "这些行保留全段回看极值、分散约束、策略族与逐段训练的差别。资金或卖点的不同名称不保证产生不同交易。顺序重选从 2017–2022 年训练开始，在 2025、2026 年初按此前数据更新，模型家族仍有后验选择。",
        "",
        *short(g, SEARCH + WALK),
        "",
        "## 分年胜笔、年收益及累计曲线",
        "",
        *details(g, FOCUS),
        "",
        "## 联合成交压力",
        "",
        "同一起点。撤销早期开盘代理，非直接竞价成交要求至少五根分钟线严格穿价，缺证拒绝，直接开盘价向不利方向一分并受限价和行情约束。连续持有至能按规则卖出。",
        "",
        *short(lookup(z, b.G, "joint"), FOCUS),
        "",
        "## 近期独立空仓起算",
        "",
        "2025-01-16 至 2026-12-04，直接竞价记录覆盖相对较好。起点清空仓位和成交历史，故同年度结果可与上表不同。",
        "",
        *details(lookup(z, b.R), FOCUS),
        "",
        "## 2020 年起连续运行",
        "",
        "独立从 2020 年首个交易日空仓起算，跨年保留持仓和已平仓记录。2023 年包括 4 月 10 日前的数据，2026 年截至 12 月 4 日。",
        "",
        *details(lookup(z, b.MAIN), FOCUS),
        "",
        "## 归档名称",
        "",
        "完整年表分别来自[原方案与主网格](accounts/annual.csv)、[卖点扩展](exits/exit_annual.csv)、[防守](defensive/high_annual.csv)、[择时](rotation/rot_annual.csv)、[单仓复核](challenge/final_solo.csv)及[份额对照](attribution/cycle_rates.csv)。表内 0 年表示该起点全段。固定端点在份额对照中以 low 或 high 表示。",
        "",
        "| 中文名 | 统计代号 |",
        "|---|---|",
        *[f"| {v} | {k} |" for k, v in NAMES.items()],
    ]
    return "\n".join(rows) + "\n"
