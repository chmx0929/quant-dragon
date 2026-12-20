"""定量附录。只引用有可复核同口径结果的账户，无需在线调用。"""

from __future__ import annotations

import pandas as pd

from . import annual as yr
from . import basis as b
from .suite import table

K, G = yr.FIXED
FOCUS = "v4 S D2 W A Safety Original K K15W WK GK H_Kpair H_G50".split() + [K, G]


def scaled(method):
    if method == "prior":
        base = table("risk_years", "stress").query(
            "year==0 and target==0.15 and lookback==242"
        )
    else:
        base = table("equal", "stress")
        base = base.query(
            "kind=='vol' and target==.15" if method == "sameVol" else "kind=='gross'"
        )
    frames = [base]
    for k, step in (("rot_equal", "rotation"), ("high_risk", "defensive")):
        x = table(k, step)
        frames.append(x[x.method == method])
    z = pd.concat(frames, ignore_index=True).query("mode=='matched'").set_index("tag")
    assert z.index.is_unique
    return z.loc[FOCUS]


def risk(frame):
    v = scaled("sameVol")
    g = scaled("sameGross")
    p = scaled("prior")
    base = yr.lookup(frame)
    rows = [
        "| 账户 | 原夏普 | 等波动收益 | 等波动回撤 | 等市值收益 | 历史波动控制收益 | 实现波动 | 回撤 | 夏普 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for k in FOCUS:
        x, y, z = v.loc[k], g.loc[k], p.loc[k]
        assert abs(x.vol - 0.15) < 1.0e-8 and abs(y.mean_gross - 0.14) < 1.0e-8
        rows.append(
            f"| {yr.name(k)} | {base.loc[k, 0].sharpe:.3f} | {x.gain:+.2%} | {x.dd:.2%} | {y.gain:+.2%} | {z.gain:+.2%} | {z.vol:.2%} | {z.dd:.2%} | {z.sharpe:.3f} |"
        )
    return rows


def both(x):
    return f"{x.gain:+.2%} / {x.dd:.2%}"


def execution(frame):
    modes = ("matched", "direct", "five", "late", "joint")
    cols = [yr.lookup(frame, b.G, k) for k in modes]
    delay = (
        table("final_delay", "challenge")
        .query("mode=='joint_late' and origin==20230410 and year==0")
        .set_index("tag")
    )
    rows = [
        "| 账户 | 主估价 | 停用早期代理 | 盘中五根 | 晚卖一天 | 联合压力 | 联合再延卖 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for k in FOCUS:
        rows.append(
            "| "
            + yr.name(k)
            + " | "
            + " | ".join([both(v.loc[k, 0]) for v in cols] + [both(delay.loc[k])])
            + " |"
        )
    return rows


def rolling(frame):
    cols = [yr.lookup(frame, k) for k in (20110101, b.MAIN, b.G, b.R)]
    rows = [
        "| 账户 | 2011–2016 | 2020 年起 | 主板注册制后 | 2025-01-16 起 |",
        "|---|---:|---:|---:|---:|",
    ]
    for k in FOCUS:
        rows.append(
            "| "
            + yr.name(k)
            + " | "
            + " | ".join([both(v.loc[k, 0]) for v in cols])
            + " |"
        )
    return rows


def pressure():
    summary = table("seq_risk", "sequence")
    desc = {
        "single": "仅一侧漏买一次",
        "double": "任意两次单侧漏买",
        "common": "共同漏买一天",
        "both": "共同漏买两天",
        "sale": "单侧漏卖一次",
        "day": "一侧当天买卖均中断",
    }
    rows = [
        "| 事件 | 次数 | 双 K 改变净值次数 | 双 K 最低收益 / 最差回撤 | G/K 最低收益 / 最差回撤 | 联合下双 K 最差回撤 | 联合下 G/K 最差回撤 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    q = summary[summary.subset == "all"].set_index(["kind", "tag", "mode"]).sort_index()
    for kind, label in desc.items():
        x, y = (q.loc[kind, k, "matched"] for k in yr.FIXED)
        a, c = (q.loc[kind, k, "joint"] for k in yr.FIXED)
        rows.append(
            f"| {label} | {x.trials:,.0f} | {x.changed:,.0f} | {x.gain_min:+.2%} / {x.dd_max:.2%} | {y.gain_min:+.2%} / {y.dd_max:.2%} | {a.dd_max:.2%} | {c.dd_max:.2%} |"
        )
    return rows


def boot():
    frame = (
        table("rot_boot", "rotation")
        .query("block==3")
        .set_index(["tag", "reference"])
        .sort_index()
    )
    rows = [
        "| 方案 | 同期对照 | 收益较高频率 | 胜率较高频率 | 回撤较低频率 | 夏普差中间 95% |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for k, fixed in ((K, "H_Kpair"), (G, "H_G50")):
        for ref in ("v4", "W", "K", "Original", fixed):
            x = frame.loc[k, ref]
            rows.append(
                f"| {yr.name(k)} | {yr.NAMES[ref]} | {x.gain_up:.2%} | {x.win_up:.2%} | {x.lower:.2%} | {x.sharpe_p025:+.3f} 至 {x.sharpe_p975:+.3f} |"
            )
    return rows


def render(frame):
    text = [
        "# 同风险、成交压力和跨期对比",
        "",
        "[研究结论](README.md) · [逐年](ANNUAL.md) · [规则](METHOD.md) · [逐笔归因](EVIDENCE.md) · [复算](REPRODUCE.md) · [历史局限](../../docs/A21337_VALIDATION.md)",
        "",
        "基准日为 2023-04-10，主区间至 2026-12-04，887 个交易日。各表均为历史重放，未计费用、税费、容量、整手和本金限制。只有已实际平仓的模拟交易参与胜率，未清仓按收盘盯市。",
        "",
        "## 同风险比较",
        "",
        "把全程波动缩放到 15% 或日均持股市值占比缩到 14% 需要预先知道全段结果，只用于归因。另列历史波动控制。只用截至每个空仓收盘的过去 242 天原组合日收益，满 121 天后按目标 15% 除以历史年化样本波动，最多使用 100% 资金。未满照常，持有期不调整。实际波动可超过目标。留现不计息。",
        "",
        *risk(frame),
        "",
        "同波动口径下，原均衡与 G/K 四日更接近。以已知历史调节留现时，双 K 四日保留更多收益，也承担更高实际波动。不能将后两组指标中的 15% 解释为事前保证。",
        "",
        "## 成交条件",
        "",
        "每格为累计收益 / 最大收盘回撤。模拟按每个情景从头重走，成交变化会引发后面的选股、额度和持有期变化。五根、联合压力和延卖的精确定义见[成交约定](METHOD.md)。",
        "",
        *execution(frame),
        "",
        "## 两个子账户的中断",
        "",
        "每类最低收益和最大回撤分别取极值，可能来自不同事件。单侧一次试验为 134 个有信号的次晨乘两侧，未下单也纳入分母。任意两次单侧试验包含同一天的两侧，一起漏买两天则可能同时影响四张单。单次漏卖和单侧全部中断覆盖每个交易日。没有把情景占比解释为实际发生概率。",
        "",
        *pressure(),
        "",
        "[完整情景与最差日](sequence/seq_risk.csv) · [中断后逐笔记录](sequence/detail.zip) · [暂停新增反证](challenge/final_pause.csv)",
        "",
        "## 起点与年限",
        "",
        "每格为累计收益 / 最大收盘回撤。早期压力窗与其余区间分开，历史报价、成分、风险和分钟证据更薄弱。其他起点各自空仓开始、历史独立累积、终点一致，相互重叠。时间长度不一，只适合同列对照。",
        "",
        *rolling(frame),
        "",
        "## 配对重抽样",
        "",
        "把同期各账户的自然月按三个月的连续循环块同步抽取，保留块内净值变化和已平仓记录，重复 10,000 次。夏普差取 2.5% 和 97.5% 分位。未在块间重建已经持有的证券，不覆盖交易顺序的全部不确定性。频率代表条件重抽样结果，不是未来获胜概率。显著性及多次挑选另见[反证](EVIDENCE.md)。",
        "",
        *boot(),
        "",
        "数据来自[同风险](stress/equal.csv)、[历史波动控制](stress/detail.zip)、[防守](defensive/high_risk.csv)、[资金调整](rotation/rot_equal.csv)、[延卖核验](challenge/final_delay.csv)、[配对抽样](rotation/detail.zip)。",
    ]
    return "\n".join(text) + "\n"
