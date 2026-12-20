"""固定持仓和信号，比较计划多等一天、保护与分批改变的路径。"""

from __future__ import annotations

import numpy as np

from .gate_report import SOURCES, relative
from .intrareport import line
from .publication import ROOT, display, export, pct, stamp
from .storage import get
from .supplement import triple

COMPARE = {
    "normal": "原条件",
    "expire": "到期就卖，禁止续持",
    "next": "仍看强弱，只许续一晚",
    "ignore": "不设续持强度门，仍最多四晚",
    "bypass": "不设续持强度门，只许续一晚",
    "unprotected": "关闭快侧利润保护",
    "together": "慢侧两份都按第二份时间卖",
}
KIND = {
    "continue": "后续按原规则 / 当晚触发卖",
    "one": "到期仅续一晚 / 到期触发卖",
    "one_more": "已续期后仅再续一晚 / 当晚触发卖",
    "guard": "利润保护 / 取消保护",
    "split": "慢侧分批 / 两份均按第二份规则",
}
LABELS = {
    "slow": "慢侧",
    "before": "通常期限以前已有卖出义务",
    "draw": "突破回撤",
    "better": "更好候选",
    "market": "市场分不足",
    "strength": "强度分不足",
    "guard": "保护",
    "yes": "允许首晚续持",
    "censored": "样本结束",
}


def verify(c, t, a):
    assert len(c) == len(t) == 1203 and len(a) == 84
    assert get("holding", "checks").delta.max() < 1e-9
    key = ["source", "tag", "signal", "wallet"]
    assert not c.duplicated(key).any() and not t.duplicated(key + ["kind", "day"]).any()
    assert (c.signal < c.buy).all() and (t.day >= t.buy).all()
    assert set(a.case) == set(COMPARE)
    assert set(t.kind) == set(KIND)
    for k in ["yes", "no"]:
        f = t["first_" + k]
        g = t["last_" + k]
        assert ((f == 0) | ((t.buy < f) & (g >= f))).all()
        assert (g.eq(0) == f.eq(0)).all()
    np.testing.assert_allclose(t.current + t.others + t.later, t.total, atol=1e-9)
    np.testing.assert_allclose(
        np.log1p(t.gain_yes) - np.log1p(t.gain_no), t.total, atol=1e-9
    )
    p = t.merge(c[key + ["due", "nights", "split"]], on=key, validate="many_to_one")
    normal = a[a.case == "normal"]
    np.testing.assert_array_equal(
        c.groupby(["tag", "source"]).nights.sum(),
        normal.set_index(["tag", "source"]).sort_index().extended,
    )
    x = p[p.kind.eq("continue")].groupby(key).size()
    y = c[c.nights.gt(0)].set_index(key).sort_index().nights
    assert x.index.equals(y.index)
    np.testing.assert_array_equal(x, y)
    ref = p[~p.kind.isin(["one", "one_more"])].merge(
        normal, on=["source", "tag"], validate="many_to_one"
    )
    for m in ("gain", "dd", "sharpe", "win"):
        np.testing.assert_allclose(ref[m + "_yes"], ref[m], atol=1e-9)
    return p


def fmt(x):
    return f"{x:+.4f}" if abs(x) >= 0.00005 else "≈0"


def report(c, p, a):
    q = a.set_index(["tag", "source", "case"]).sort_index()
    d = [
        "# 同一笔仓位多持一晚，结果会怎样",
        "",
        "[主要结果](README.md) · [判断条件](APPROACH.md) · [事后诊断约定](HOLD_NOTE.md) · [换股条件](DECISIONS.md) · [数据局限](../../docs/A21337_VALIDATION.md)",
        "",
        "L35 的 19 笔主动续期中，8 笔使期末净值提高、11 笔降低。注册制后按严格估价，允许续持时的累计收益为 +729.69%，到期就发卖单为 +549.57%。差异受少数赢家和交易衔接影响，不能由此推断每次延长都合算，或 H7 已经能够稳定预测次日涨跌。",
        "",
        "## 1　先核对旧股到了哪一步",
        "",
        "2023-04-10 至 2026-12-04，严格估价，忽略费用、整手、容量与本金限制。每笔只在首个通常到期日归类一次，快侧领涨第 4 天，突破第 3 天。以下各类按表头从左往右先归先算。到期前已触发的均归入提前触发，包括发过卖单而没有卖掉的情况。保护一栏只计强度和市况通过后仍被保护拦下的首次决定。",
        "",
        "| 方案 | 快侧买到 | 提前触发 | 突破回撤 | 更好候选 | 市场不足 | 强度不足 | 保护 | 续期笔数 | 续期夜数 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for k in ("L35", "L45_U"):
        z = c[c.source.eq("strict") & c.tag.eq(k) & c.wallet.eq(0)]
        d.append(
            line(
                k,
                len(z),
                *(
                    int((z.reason == x).sum())
                    for x in (
                        "before",
                        "draw",
                        "better",
                        "market",
                        "strength",
                        "guard",
                        "yes",
                    )
                ),
                int(z.nights.sum()),
            )
        )
    d += [
        "",
        "对 L35 来说，市场分 M5 在到期续期时拦了 9 笔。它在[判断新候选能否替换](DECISIONS.md)的 46 次机会里没有额外拦截。这两个场景的条件和分母不同。19 笔曾续期的快侧仓位中 11 笔领涨、8 笔突破。",
        "",
        "## 2　只改一笔，其他订单继续按原规则",
        "",
        "下表先将首次满足条件的持仓分成实际续持和强度不够两组。在市场合格、没有优先退出或保护挡住时，分别假设只多放一晚和到期就发卖单。第二晚以后不再续期。这两组都用同样的一夜尺度。后面几行保留原策略，单独关闭一笔续期、一次保护或一笔分批。各列按左侧动作的期末净值除以右侧动作的期末净值再减一计算。",
        "",
        "| L35 严格估价 | 重放次数 | 提高 / 平 / 降低 | 相对终值中位数 | 最低 | 最高 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    x = p[p.source.eq("strict") & p.tag.eq("L35")]
    first = p[p.kind.eq("continue") & p.day.eq(p.due)]
    y = first[first.source.eq("strict") & first.tag.eq("L35")]
    assert len(y) == 19 and relative(y) == "8 / 0 / 11"
    assert sum(y.leg == 0) == 11 and sum(y.leg == 1) == 8
    for label, v in (
        ("H7 过线，仅续一晚 / 到期卖", x[x.kind.eq("one") & x.extended]),
        ("H7 未过，仅续一晚 / 到期卖", x[x.kind.eq("one") & ~x.extended]),
        ("首次到期按原规则继续 / 到期卖", y),
        ("已续过，最多再续一晚 / 当晚触发卖", x[x.kind.eq("one_more")]),
        ("保留利润保护 / 单笔取消", x[x.kind.eq("guard")]),
        ("慢侧原分批 / 两份同用第二份规则", x[x.kind.eq("split") & x.split]),
    ):
        r = np.expm1(v.total)
        d.append(
            line(
                label,
                len(v),
                relative(v),
                *(pct(z, True) for z in (r.median(), r.min(), r.max())),
            )
        )
    d += [
        "",
        "只比较多一晚时，强度过线组的中位效果为负，未过线组为正。仅凭这批记录不能证明分数越高续一晚越有利。已经多持过一次的 18 个后续晚上中，有 10 次再续一晚更有利。它们来自同一批强势交易，不能当作独立样本。慢侧有 12 笔曾触发分批条件，其中 1 笔两份同晚触发，表内只看另外 11 笔。",
        "",
        "## 3　19 笔续持逐一改为到期卖",
        "",
        "只对列出的这一笔快侧仓位关掉续期，仍保留原买入、报价、交易限制和其余仓位的规则。后续资金和信号重算。两种卖出日为模拟成交日，不保证比触发晚恰好一个交易日。对数净值差拆为这笔快侧、决定当晚起的新信号和其余在先信号。再取指数减一得到相对终值。不同干预之间禁止加总。",
        "",
        "| 买日 | 股票 | 类型 | 到期决定日 | H7 / M5 | 续几晚 | 原卖日 / 不续卖日 | 该笔 | 后续 | 其他 | 续持相对终值 |",
        "|---|---|---|---|---:|---:|---|---:|---:|---:|---:|",
    ]
    for r in y.sort_values("buy").itertuples():
        d.append(
            line(
                stamp(r.buy),
                display(r.symbol, r.buy),
                ("领涨", "突破")[r.leg],
                stamp(r.day),
                f"{r.h:.1f} / {r.m:.1f}",
                r.nights,
                f"{stamp(r.first_yes)} / {stamp(r.first_no)}",
                fmt(r.current),
                fmt(r.later),
                fmt(r.others),
                pct(np.expm1(r.total), True),
            )
        )
    best = y.loc[y.total.idxmax()]
    worst = y.loc[y.total.idxmin()]
    assert best.symbol == "600237.SH" and worst.symbol == "000066.SZ"
    d += [
        "",
        f"- 铜峰电子在首次到期时续持，相对这笔到期卖的期末净值高 {pct(np.expm1(best.total))}，主要来自原股本身。这里两条路径都持有过铜峰电子，另有[整轮都未买入的试验](CYCLES.md)。",
        f"- 中国长城延长两晚，期末净值相对变化 {pct(np.expm1(worst.total), True)}，其中这笔的对数差为 {fmt(worst.current)}，随后机会的对数差为 {fmt(worst.later)}。原股损失与错过后续机会同时发生。",
        "",
        "## 4　整段账户从头重算",
        "",
        "各方案的信号、预算和执行规则维持原样。关闭续持仍可因其他规则提前退出。放开 H7 只影响续持，换股仍需比较候选和持仓分。慢侧第一份跟第二份同时卖，既可能提早也可能推后，依旧允许实际延卖。下表为严格估价。",
        "",
        "| 方案 | 变化 | 续持夜数 | 胜率 | 累计收益 | 最大收盘回撤 | 年化波动 | 夏普 |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for k in ("L35", "L45_U"):
        for case, label in COMPARE.items():
            b = q.loc[k, "strict", case]
            d.append(
                line(
                    k,
                    label,
                    int(b.extended),
                    pct(b.win),
                    pct(b.gain, True),
                    pct(b.dd),
                    pct(b.vol),
                    f"{b.sharpe:.3f}",
                )
            )
    d += [
        "",
        "整段允许续期比完全禁止更好，删除强度门后 L35 的累计收益从 +729.69% 下降到 +714.46%，胜率反而上升，回撤稍小。关掉保护后原估价和严格估价的累计收益均提高，但严格估价波动变大、夏普降低。慢侧保留分批对本段夏普较有帮助。七项改动的组合效应另见[按顺序分摊](ATTRIBUTION.md)。",
        "",
        "## 5　换一个起点或成交假设",
        "",
        "下面三格都是胜率 / 累计收益 / 最大收盘回撤。最后一栏为每笔首次决定独立重算，比较原方案和只把这一笔改为到期卖。早段各自开账，采用原估价。2025-01-16 起另开账时用严格估价。联合延卖需要非竞价至少 5 根分钟线穿价，开盘按不利一分，卖出统一推迟一日。",
        "",
        "| 估价与时期 | 方案 | 按原规则 | 不续 | 最多一晚 | 单笔续持提高 / 平 / 降低 |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for source, label in SOURCES.items():
        for k in ("L35", "L45_U"):
            m = first[(first.source == source) & (first.tag == k)]
            d.append(
                line(
                    label,
                    k,
                    *(
                        triple(q.loc[k, source, name])
                        for name in ("normal", "expire", "next")
                    ),
                    relative(m),
                )
            )
    d += [
        "",
        "两段早期历史的 L35 都是禁止续期更好，较新的另开账结果只许一晚表现更好。这些是看过样本后的固定对照，不转成新的择时开关。严格估价和成交压力都不能证明当时实际成交。需要未参与挑选的行情才能进一步验证。",
        "",
        "[每笔首次资格](holding_choices.csv) · [逐笔完整重放](holding_changes.csv) · [整段账户](results/holding/summary.csv) · [交叉核对](results/holding/checks.csv) · [计算逻辑](holding.py)",
        "",
        "两张逐笔表按 source、tag、signal、wallet 关联，wallet 为 0 指快侧、1 指慢侧。day 为本次决策日，due 指通常到期的决策日，original 指首次实际卖出触发日。每次比较中 yes 指说明的前一种做法，no 指后一种。total 为对数净值差。不同动作有时会得到相同卖出日期及收益，卖出委托未成交时仍延续。",
        "",
    ]
    return "\n".join(d).encode()


def make():
    c = get("holding", "census")
    v = get("holding", "trials")
    a = get("holding", "summary")
    p = verify(c, v, a)
    c.insert(0, "场景", c.source.map(SOURCES))
    c.insert(1, "到期状态", c.reason.map(LABELS))
    p.insert(0, "场景", p.source.map(SOURCES))
    p.insert(1, "比较", p.kind.map(KIND))
    p.insert(2, "相对终值变化", np.expm1(p.total))
    return {
        "HOLDING.md": report(c, p, a),
        "holding_choices.csv": export(c),
        "holding_changes.csv": export(p),
    }


if __name__ == "__main__":
    files = make()
    if any((ROOT / f).exists() for f in files):
        raise FileExistsError("仅首次生成，禁止覆盖")
    for f, buf in files.items():
        with (ROOT / f).open("xb") as fp:
            fp.write(buf)
