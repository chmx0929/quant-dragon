"""把每个可比时点的账户重放整理为中文决策表。不会回写原始交易或行情。"""

from __future__ import annotations

import numpy as np

from .intrareport import ALL, FOCUS, line
from .publication import ROOT, display, export, pct, stamp
from .storage import get
from .supplement import triple

REASONS = dict(
    occupied="快侧空仓",
    different="已持同股",
    slot="快侧第二格已用",
    eligible="快侧对该股无预算",
    budget="可预留不足5%",
    age="未到第二日",
    market="市场分不足",
    quality="候选分不足",
    edge="领先不足40分",
    go="发出换入单",
)
SOURCES = dict(
    main="原估价",
    strict="严格估价",
    late="严格估价加联合延卖",
    recent="2025-01-16 起另开账",
    past="2017 至 2022",
    early="2011 至 2016",
)


def check(seen, turn, all_runs):
    a = get("gates", "checks")
    assert len(a) == len(all_runs) == 72 and a.delta.max() < 1e-9
    assert len(seen) == 3148 and len(turn) == 950
    cols = ["source", "tag", "signal"]
    for v in (seen, turn):
        assert not v.duplicated(cols).any()
        assert (v.day > v.signal).all()
    assert (seen.passed >= 7).equals(seen.eligible)
    assert seen.stop.eq("go").equals(seen.booked)
    assert (seen.bought <= seen.booked).all()
    eligible = seen[seen.eligible].set_index(cols)
    z = turn.set_index(cols)
    assert eligible.index.equals(z.index)
    for name in ("booked", "day", "quality", "market", "edge", "strength"):
        assert eligible[name].equals(z[name])
    assert (eligible.old == z.before).all() and (eligible.name == z.after).all()
    assert (
        eligible.booked
        == (
            (eligible.quality >= eligible.quality_min - 1e-9)
            & (eligible.edge >= 40 - 1e-9)
        )
    ).all()
    assert (eligible.strength + eligible.edge - eligible.quality).abs().max() < 1e-8
    assert (eligible.bought == (z.filled & z.booked)).all()
    np.testing.assert_allclose(z.prior + z.target + z.later, z.total, atol=1e-9)
    np.testing.assert_allclose(
        np.log1p(z.gain_yes) - np.log1p(z.gain_no), z.total, atol=1e-9
    )
    refs = all_runs[all_runs.case == "normal"].set_index(["source", "tag"]).sort_index()
    assert len(refs) == 24
    expected = seen.groupby(["source", "tag"])[["booked", "bought"]].sum()
    np.testing.assert_array_equal(refs[["switched", "switch_buys"]], expected)
    c = turn.merge(refs.reset_index(), on=["source", "tag"], validate="many_to_one")
    for key in ("gain", "dd", "sharpe"):
        np.testing.assert_allclose(
            c[key], np.where(c.booked, c[key + "_yes"], c[key + "_no"]), atol=1e-9
        )


def relative(df):
    a = df.total
    return f"{sum(a > 1e-9)} / {sum(abs(a) <= 1e-9)} / {sum(a < -1e-9)}"


def names(x):
    return display(x.before, x.signal) + " → " + display(x.after, x.signal)


def row(x):
    return line(
        stamp(x.signal),
        names(x),
        f"{x.strength:.2f}",
        f"{x.quality:.2f}",
        f"{x.edge:.2f}",
        f"{x.market:.2f}",
        "是" if x.filled else "否",
        *(
            f"{v:+.4f}" if abs(v) >= 0.00005 else "≈0"
            for v in (x.prior, x.target, x.later)
        ),
        pct(np.expm1(x.total), True),
    )


def report(seen, turn, all_runs):
    q = all_runs.set_index(["source", "tag", "case"]).sort_index()
    d = [
        "# 哪些换股判断实际影响了账户",
        "",
        "[主要发现](README.md) · [规则与分数](APPROACH.md) · [核验约定](GATES_NOTE.md) · [逐次成交](SWITCHES.md) · [一轮中断的影响](CYCLES.md) · [历史数据限制](../../docs/A21337_VALIDATION.md)",
        "",
        "从新首名出现当晚的账户出发。先检查能不能换，再检查该不该换。保留原条件，单独把当晚候选质量与领先幅度的判断倒过来，按原有规则重新走完后续交易。全部机会都从当时已有的状态开始，次日是否穿价只用于成交。这里的终值变化用于事后核对，不能反过来指定某晚必须卖出。",
        "",
        "## 1　收盘时还剩多少机会",
        "",
        "2023-04-10 至 2026-12-04，严格估价。每行表示满足该行以及此前条件的收盘数。空仓时仍可按常规方式开仓。最后两行分别在收盘和次日判断。同步换股可以恰逢原定卖出，也可能是候选触发提前卖。",
        "",
        line("条件", *(ALL[k] for k in FOCUS)),
        "|---|---:|---:|---:|---:|",
    ]
    tests = (
        "两道门至少有一个首名且有次日",
        "快侧有旧仓",
        "两侧都未持候选股",
        "快侧恰有一笔旧仓",
        "快侧允许买候选股",
        "可预留至少快侧净值 5%",
        "至少持有到第 2 日收盘",
        "M5 不低于 −10",
        "L35 的 Q3 ≥ 0，L45_U 的 Q7 ≥ 20",
        "候选领先 H7 至少 40 分并发单",
        "次日按估价成交",
    )
    strict = seen[seen.source == "strict"]
    for i, label in enumerate(tests):
        cells = []
        for k in FOCUS:
            x = strict[strict.tag == k]
            cells.append(int((x.passed >= i).sum() if i <= 9 else x.bought.sum()))
        d.append(line(label, *cells))
    d += [
        "",
        "严格估价的 L35 在 64 次持仓遇到首名中，3 次该侧无资格，15 次尚在首日。剩下 46 次，市场门没有再单独筛掉一次，20 次被质量拦下，再有 20 次被领先幅度拦下。留下 6 次，其中 3 次原股已有独立的卖出理由。市场分仍参与到期续持、利润保护，市场强弱也会改变调拨。不能据此推断所有市场指标都无效。",
        "",
        "## 2　只改当晚一次判断",
        "",
        "除候选质量和领先幅度外，不动交易门槛。比较同一天放行相对拒绝的期末净值，提高 / 持平 / 降低按此方向统计。原来拒绝而放行更好表示错过机会。即使新买单失败，旧仓也仍可能卖出。不同日期的干预可能改变同一笔旧仓，不能加总，也不能当成独立交易的胜率。",
        "",
        "| 估价与时段 | 方案 | 原放行数 | 放行提高 / 平 / 降低 | 原拒绝数 | 改放行提高 / 平 / 降低 | 原拒绝中放行可买到 |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for src, v in SOURCES.items():
        for k in FOCUS if src == "strict" else ("L35", "L45_U"):
            s = turn[(turn.source == src) & (turn.tag == k)]
            on = s[s.booked]
            off = s[~s.booked]
            d.append(
                line(
                    v,
                    ALL[k],
                    len(on),
                    relative(on),
                    len(off),
                    relative(off),
                    int(off.filled.sum()),
                )
            )
    d += [
        "",
        "## 3　L35 实际放行的 6 次，以及放弃的 3 个例子",
        "",
        "下表使用严格估价，日期为收盘决定日。前六行是原模拟规则放行，末三行是当时拒绝的假设放行。早于当晚、当晚和晚于当晚的原始买入信号，分别归于原仓、当晚、后续三组，均合并两侧。三列是组合净值的自然对数差，可相加，取指数减一得到右栏的相对终值。右栏与某只股票的单日涨幅无关。",
        "",
        "| 信号日 | 旧仓 → 候选 | H7 | Q3 | Q3−H7 | M5 | 放行买到 | 原仓 | 当晚 | 后续 | 放行相对拒绝 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    a = turn[(turn.source == "strict") & (turn.tag == "L35")]
    assert (
        len(a[a.booked]) == 6
        and relative(a[a.booked]) == "4 / 0 / 2"
        and relative(a[~a.booked]) == "11 / 2 / 27"
    )
    d.extend(row(x) for x in a[a.booked].itertuples())
    for day in (20230830, 20240306, 20240924):
        x = a[a.signal == day].iloc[0]
        assert not x.booked
        d.append(row(x))
    d += [
        "",
        "- 2023-08-30 的晋控煤业仍强，候选质量过线但落后持仓。提前换掉它会错过原股随后大部分涨幅。",
        "- 2024-03-06 候选虽领先，幅度不到 40。若破例放行，换入与随后其他机会均有帮助。这是当时错过的正例。",
        "- 2024-09-24 铜峰电子进入原定退出期。若当晚强制通过比较，就会打断续持。即便候选次日没有买到，卖出义务仍然有效。它与[共同漏掉整轮买入](CYCLES.md)是两个不同的试验。",
        "",
        "## 4　改变整段规则，重新演算资金与持仓",
        "",
        "放开指每次都绕过质量和相对领先两项，关闭指每次拒绝这两项。两种情况下仍保留市场与现金约束、独立的慢侧、到期、保护、通常开仓和成交条件。表内各格依次为胜率 / 累计收益 / 最大收盘回撤。申报和买到按放开后重跑的路径统计，不等于原路径上的可比次数。",
        "",
        "| 时段 | 方案 | 按原判断 | 放开 | 关闭 | 放开后申报 / 买到 | 原判断 / 关闭夏普 |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for src, v in SOURCES.items():
        for k in FOCUS if src == "strict" else ("L35", "L45_U"):
            b, c, e = (q.loc[src, k, key] for key in ("normal", "always", "never"))
            d.append(
                line(
                    v,
                    ALL[k],
                    triple(b),
                    triple(c),
                    triple(e),
                    f"{int(c.switched)} / {int(c.switch_buys)}",
                    f"{b.sharpe:.3f} / {e.sharpe:.3f}",
                )
            )
    left, right = (q.loc["late", "L35", state] for state in ("normal", "never"))
    d += [
        "",
        f"严格估价再叠加非竞价至少 5 根分钟线穿价、开盘不利一分和每份卖单延迟一日，L35 换股相对关闭的累计收益只多 {(left.gain - right.gain) * 100:.2f} 个百分点，回撤少 {(right.dd - left.dd) * 100:.2f} 个百分点，胜率低 {(right.win - left.win) * 100:.2f} 个百分点。连同早段没有重复出相同优势的结果，暂不能把换股判断视为稳定的超额来源。",
        "",
        "2011 至 2016、2017 至 2022 各用原估价单独开账。2025-01-16 起用严格估价另开账，与注册制后主段有重合。已使用该段历史做过多轮挑选。全部结果未计本金、容量、费用及整手，不能证明实际执行或未来收益。",
        "",
        "[每晚条件](decision_funnel.csv) · [逐次改变及分解](decision_flips.csv) · [整体改变](results/gates/summary.csv) · [独立记账核对](results/gates/checks.csv) · [计算代码](gates.py)",
        "",
        "逐晚表的 available 为最多可冻结的钱占本侧净值的比例，freeze 是期初总资金取 1 的预留金额。eligible 表示已经通过市场和此前各项。stop 列只记录第一项失败。逐次改变表中 total 为放行减拒绝的对数净值差，advantage 为原决定减改变一次后的对数净值差。两张表都包含四组规则的六种时段或估价，不能跨组汇总为独立事件。",
        "",
    ]
    return "\n".join(d).encode()


def make():
    s = get("gates", "seen")
    t = get("gates", "turn")
    z = get("gates", "summary")
    check(s, t, z)
    s.insert(0, "方案", s.tag.map(ALL))
    s.insert(1, "场景", s.source.map(SOURCES))
    s.insert(2, "筛选结果", s.stop.map(REASONS))
    t.insert(0, "方案", t.tag.map(ALL))
    t.insert(1, "场景", t.source.map(SOURCES))
    t.insert(2, "放行相对拒绝终值", np.expm1(t.total))
    return {
        "DECISIONS.md": report(s, t, z),
        "decision_funnel.csv": export(s),
        "decision_flips.csv": export(t),
    }


if __name__ == "__main__":
    files = make()
    if any((ROOT / f).exists() for f in files):
        raise FileExistsError("仅首次生成，禁止覆盖")
    for f, buf in files.items():
        with (ROOT / f).open("xb") as fp:
            fp.write(buf)
