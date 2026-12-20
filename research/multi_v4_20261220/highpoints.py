"""把新网格未惩罚的夏普高点单列。用全体结果作反证，不用这些日子选股。"""

from __future__ import annotations

from dataclasses import replace
from itertools import combinations

import numpy as np
import pandas as pd

from . import audit, companion, engine, metrics, priority
from .checks import ROOT, pct, triple
from .counterfactual import remove
from .resilience import mapped, matrix
from .universe import MAIN, G, R


def extremes(a, bank, allrows):
    from research.d2w_v4_20261220.multiple import signs

    from .checks import frame
    from .inference import vectors
    from .rules import REF

    section = allrows[allrows.window == "Reg"]
    grid = matrix(bank)[0]
    text = [
        "# 新增低相关网格的夏普单点",
        "",
        "[主结论](README.md) · [低相关试验](CORRELATION.md) · [年度表](ANNUAL.md) · [历史数据限制](../../docs/A21337_VALIDATION.md)",
        "",
        "这些单点按主估价夏普从已见完整区间选出，用于说明多次选择的影响。数据截至 2026-12-04。首年从 2023-04-10 起。收益和回撤用全账户净值，胜负按平仓。压力情景和删单均重算全部后续交易。",
        "",
    ]
    for name, z in [
        ("不限制新增次数", section),
        ("满足实质多仓门槛", section[section.valid > 0]),
    ]:
        row = z.loc[z.sharpe.idxmax()]
        key = int(row.gate_id)
        rule = priority.view(grid[int(row.action)])
        t = mapped(a.tape, key)
        g, d, err = audit.verify(replace(a, tape=t), rule, G)
        m = metrics.measure(g)
        np.testing.assert_allclose(
            [m[c] for c in ("gain", "sharpe", "dd", "n")],
            [row[c] for c in ("gain", "sharpe", "dd", "n")],
            atol=1.0e-9,
        )
        lots = d["trades"]
        more = lots[lots["add"]]
        assert g.held.iloc[-1] == 0 and err < 1e-9
        parent = bank[row.parent]
        ref = metrics.measure(engine.sim(t, parent)[0])
        threshold = "20 与 60 日相关系数" + (
            "均值" if row.criterion == "mean" else "较高值"
        )
        assert row.criterion in ("mean", "max")
        assert rule.cap == rule.addon == 1 and rule.secondary == 10
        text.extend(
            [
                "## " + name,
                "",
                f"主仓 {row.parent}，{threshold}不超过 {row.cut:.1f}。总额上限 100%，补充仓按常规档计算，持 2 日、收盘跟踪 3%、到期按 R25。原始行 gate_id={key}、action={int(row.action)}，补充仓 {int((more.stock > 1e-11).sum())}/{len(more)} 胜，多股日 {int(m['multi'])}。",
                "",
                "下面每格为胜率 / 时段累计收益 / 最大收盘回撤，单位 %。",
                "",
                "| 方案 | 2023 | 2024 | 2025 | 2026 | 全段 | 夏普 |",
                "|---|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for tag, r in (("原主仓", parent), ("加补充仓", rule)):
            rows = pd.DataFrame(metrics.years(engine.sim(t, r)[0]))
            text.append(
                "| "
                + tag
                + " | "
                + " | ".join(triple(v) for v in rows.iloc[[1, 2, 3, 4, 0]].itertuples())
                + f" | {rows.sharpe.iat[0]:.3f} |"
            )
        text.extend(
            ["", "| 反例或检验 | 胜率 / 累计收益 / 回撤 % | 夏普 |", "|---|---:|---:|"]
        )
        both = more.nlargest(2, "log").buy.to_list()
        for case, mode, start, skip in (
            ("2020 年起", "matched", MAIN, []),
            ("2025-01-16 起", "matched", R, []),
            ("停用早期代理", "direct", G, []),
            ("盘中至少 5 根", "five", G, []),
            ("晚卖 1 日", "late", G, []),
            ("联合压力", "joint", G, []),
            ("漏中兴通讯", "matched", G, [20250819]),
            ("漏补充贡献前二", "matched", G, both),
            ("漏全段贡献前三", "matched", G, lots.nlargest(3, "log").buy.to_list()),
        ):
            v = engine.sim(t, rule, start, mode, shock=remove(t, skip))[1]
            text.append(f"| {case} | {triple(pd.Series(v))} | {v['sharpe']:.3f} |")
        eq = companion.keep_trades({"x": g}).iloc[0]
        text.append(f"| 只留现金至 15% 波动 | {triple(eq)} | {eq.sharpe:.3f} |")
        scenarios = []
        for pair in combinations(more.buy, 2):
            y = engine.sim(t, rule, shock=remove(t, pair), keep=False)
            scenarios.append([y["sharpe"], y["gain"], y["dd"]])
        h = np.array(scenarios)
        text += [
            "",
            f"原路径对数贡献最大的两次补充是{'、'.join(more.nlargest(2, 'log').name)}。"
            f"在 {len(h)} 个漏两次补充买入的组合中，夏普最低 {h[:, 0].min():.3f}，累计收益最低 {pct(h[:, 1].min(), True)}%，最大回撤最高 {pct(h[:, 2].max())}%。"
            f"夏普严格高于未受冲击原主仓 {ref['sharpe']:.3f} 的组合有 {int((h[:, 0] > ref['sharpe'] + 1e-10).sum())} 个。",
            "",
        ]
        diff = vectors(g)[0] - vectors(engine.sim(t, REF["W"])[0])[0]
        single = np.mean(signs(15) @ diff >= diff.sum() - 1.0e-10)
        p = np.mean(frame("envelope").sharpe_W >= diff.sum() - 1.0e-10)
        text += [
            f"相对 W 的季度换号单侧尾部比例 {single:.4f}，与原研究候选集最大值相比为 {p:.4f}。"
            "后者没有计入新网格，若把本次候选也并入，最大值只可能上升或保持不变，故这里只给出联合筛选惩罚的下界。",
            "",
            "| 相关系数上限 | 胜率 / 累计收益 / 回撤 % | 补充成交 | 夏普 |",
            "|---|---:|---:|---:|",
        ]
        near = section[
            (section.action == row.action) & (section.criterion == row.criterion)
        ]
        for y in near.sort_values("cut").itertuples():
            text.append(
                f"| {y.cut:.1f} | {triple(y)} | {int(y.added)} | {y.sharpe:.3f} |"
            )
        text.append("")
    return "\n".join(text)


def check(a, bank, table):
    assert extremes(a, bank, table) == (ROOT / "HIGHS.md").read_text(encoding="utf-8")
    print("未惩罚极值、相邻阈值与双漏单复核一致。", flush=True)
