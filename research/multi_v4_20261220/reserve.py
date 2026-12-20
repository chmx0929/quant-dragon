"""在各账户完全空仓时，根据已经观察到的收益留下现金。只读三套归档账。"""

from __future__ import annotations

from collections import deque
from itertools import product

import numpy as np
import pandas as pd

from . import checks

SOURCES = {
    "ledger": (*checks.BASE, "Pair", "MixSolo", "MixTogether", "MixBestVol"),
    "cor_ledger": ("FaultEdge", "FaultAbsolute"),
    "lean_days": ("NoSide",),
    "duo_ledger": (checks.DUAL, checks.AMT),
    "cut_ledger": (checks.COLD, checks.ROLL),
}
SCENARIOS = tuple(product((0.15, 0.18), (121, 242, 484)))
MAIN = 0.15, 242


def accounts():
    """先对照原先报表。组合按证券和实际买入日合并，沿用同一套胜负。"""
    orig = checks.select(checks.G, "matched")
    ref = orig[orig.year.eq(0)].set_index("tag")
    dates = None
    for key, tags in SOURCES.items():
        x = checks.frame(key)
        if "mode" in x:
            x = x[x["mode"].eq("matched")]
        for tag in tags:
            g = x[x.tag.eq(tag)].set_index("day")
            if dates is None:
                dates = g.index
            assert g.index.equals(dates) and dates.is_monotonic_increasing
            assert len(g) == dates.nunique() == ref.at[tag, "days"] == 887
            assert (g.sold.sum(), g.won.sum()) == (ref.at[tag, "n"], ref.at[tag, "w"])
            assert (g.held == (g.bought - g.sold).cumsum()).all()
            assert (g.sold <= g.held.shift(fill_value=0)).all()
            assert g.cash.min() > -1e-9 and g.nav.min() > 0
            assert (g.cash[g.held.eq(0)] == g.nav[g.held.eq(0)]).all()
            base = metrics(g.nav.to_numpy())
            for field in ("gain", "dd", "vol", "sharpe", "sortino", "es"):
                np.testing.assert_allclose(base[field], ref.at[tag, field], atol=1e-8)
            yield tag, g


def streaming(g, target, window):
    """每天从前一晚的份额出发，计入当日涨跌与结算，再决定明日能用的份额。"""
    history = deque(maxlen=window)
    books = []
    prev = scale = last_cash = 1.0
    reserve = 0.0
    for x in g.itertuples():
        amount = reserve + scale * x.nav
        liquid = reserve + scale * x.cash
        if hasattr(x, "used"):
            assert scale * x.used <= last_cash - reserve + 1e-9
        assert 0 <= reserve <= liquid + 1e-9 <= amount + 2e-9
        history.append(x.nav / prev - 1)
        prev = x.nav
        # 当日订单和盈亏只受昨晚余额影响。已持仓的两侧不单独调额。
        books.append((amount, liquid, reserve, scale))
        if not x.held:
            sd = np.std(history, ddof=1) * np.sqrt(242) if len(history) >= 121 else 0
            share = min(1, target / max(sd, 1e-10))
            scale = amount * share / x.nav
            reserve = amount * (1 - share)
        last_cash = liquid
    return np.asarray(books)


def intervals(g, target, window):
    """另一种算法按相邻的全空收盘切段。整段只有期初转入的钱随原账户波动。"""
    price = np.r_[1.0, g.nav]
    # 第 i 个收益是第 i-1 次到第 i 次收盘，决策仅在收盘之后生效。
    risk = pd.Series(price).pct_change().rolling(window, min_periods=121).std()
    w = np.minimum(
        1.0, target / np.maximum(1e-10, risk.fillna(0).to_numpy() * np.sqrt(242))
    )
    begin = np.r_[0, np.flatnonzero(g.held.to_numpy()[:-1] == 0) + 1]
    end = np.r_[begin[1:], len(g)]
    returns = w[begin] * (price[end] / price[begin] - 1)
    capital = np.r_[1.0, np.cumprod(1 + returns[:-1])]
    frozen = np.repeat(capital * (1 - w[begin]), end - begin)
    scale = np.repeat(capital * w[begin] / price[begin], end - begin)
    return np.column_stack(
        (frozen + price[1:] * scale, frozen + g.cash * scale, frozen, scale)
    )


def metrics(values, initial=1.0):
    p = np.r_[initial, values]
    x = p[1:] / p[:-1] - 1
    vol = x.std(ddof=1) * np.sqrt(242)
    downside = np.sqrt(np.mean(np.minimum(0, x) ** 2) * 242)
    return dict(
        gain=p[-1] / p[0] - 1,
        vol=vol,
        sharpe=x.mean() * 242 / vol,
        sortino=x.mean() * 242 / downside,
        dd=max(1 - p / np.maximum.accumulate(p)),
        es=np.sort(x)[: int(np.ceil(len(x) * 0.05))].mean(),
        worst20=min(p[20:] / p[:-20] - 1),
    )


def evaluate():
    records = []
    for tag, g in accounts():
        for goal, n in ((0, 0), *SCENARIOS):
            if n:
                a = streaming(g, goal, n)
                np.testing.assert_allclose(
                    a, intervals(g, goal, n), atol=2e-9, rtol=1e-9
                )
                for t in (120, 121, 122, 242, 243, 484, 485, 686, 886):
                    np.testing.assert_allclose(
                        a[:t], intervals(g.iloc[:t], goal, n), atol=2e-9, rtol=1e-9
                    )
                nav = a[:, 0]
                # 否决任何持仓期间的改动，并核对一份原账户的交易量缩放后仍然自融资。
                assert np.all(
                    np.diff(a[:, 2:], axis=0)[g.held.to_numpy()[:-1] > 0] == 0
                )
                np.testing.assert_allclose(
                    np.diff(np.r_[1, nav]),
                    a[:, 3] * np.diff(np.r_[1, g.nav]),
                    atol=1e-9,
                )
            else:
                nav = g.nav.to_numpy()
            for y in (0, 2023, 2024, 2025, 2026):
                mask = (g.index // 10000 == y) if y else np.ones(len(g), bool)
                start = np.flatnonzero(mask)[0]
                z = metrics(nav[mask], nav[start - 1] if start else 1.0)
                r = g.iloc[mask]
                records.append(
                    dict(
                        tag=tag,
                        target=goal,
                        window=n,
                        year=y,
                        win=r.won.sum() / r.sold.sum(),
                        **z,
                    )
                )
            np.testing.assert_allclose(
                np.prod([1 + r["gain"] for r in records[-4:]]),
                records[-5]["gain"] + 1,
                atol=1e-10,
            )
    return pd.DataFrame(records)


def columns(head):
    return ["| 方案 | " + " | ".join(head) + " |", "|---|" + "---:|" * len(head)]


def verify(rows):
    """台账派生的时间对照与正文表须一致。"""
    base = rows[rows.year.eq(0)].set_index(["target", "window", "tag"])
    for target, n in SCENARIOS:
        m = base.loc[target, n, checks.DUAL]
        w = base.loc[target, n, "W"]
        assert m.sharpe > w.sharpe and m.vol < w.vol and m.gain < w.gain
    assert len(rows) == 595 and base.index.is_unique
    for row, tag in zip(
        checks.table("EVIDENCE", "| 方案 | 242 天，目标 15%"),
        ("v4", "D2", "W", checks.DUAL, "FaultAbsolute"),
        strict=True,
    ):
        r = base.loc[*MAIN, tag]
        assert row == [
            checks.label(tag),
            f"{r.gain:+.2%}",
            f"{r.vol:.2%}",
            f"{r.dd:.2%}",
            f"{r.sharpe:.3f}",
            f"{r.sortino:.3f}",
            f"{r.es:.2%}".replace("-", "−"),
            f"{r.worst20:.2%}".replace("-", "−"),
        ], row


def render():
    all_rows = evaluate()
    verify(all_rows)
    full = all_rows[all_rows.year.eq(0)].set_index(["target", "window", "tag"])
    order = [t for tags in SOURCES.values() for t in tags]
    out = [
        "# 能否事先设定同样的风险",
        "",
        "[研究结论](README.md) · [时间检验设计](RESERVE_PLAN.md) · [买卖规则](METHOD.md) · [成交和个股风险](EVIDENCE.md) · [历史数据限制](../../docs/A21337_VALIDATION.md)",
        "",
        "这里只用已封存的主估价，未重新选参。2023-04-10 到 2026-12-04，共 887 个交易日，忽略成本、资金规模、整手及容量。保留原始交易顺序和合并胜率。年化乘数 242，现金利率为零。早期开盘代理和样本选择偏差依然存在。",
        "",
        "每晚全部持仓结清后，用截至当晚的原账户日收益计算过去 242 个交易日的年化波动。未满 121 天或波动不高于 15% 就使用全部本金，否则将 15% 除以该波动率得到次日可用比例。预留现金也计入总净值。持仓时不调份额，直至再次全空。这里的 15% 是目标，实际波动要看后续行情。",
        "",
        "## 风险预算的实际结果",
        "",
        "胜率、累计收益、波动、回撤均为 %。同格左侧为原模拟，右侧为上述规则。索提诺用日均收益年化除以年化下行波动。下行波动对全部天数取负收益平方均值后开方。最差 5% 为最差 45 天的平均日收益，最差 20 日为最差连续 20 个交易日的复合收益。",
        "",
        *columns(
            ["胜率", "收益", "波动", "回撤", "夏普", "索提诺", "最差 5%", "最差 20 日"]
        ),
    ]
    for t in order:
        raw = full.loc[0, 0, t]
        new = full.loc[*MAIN, t]
        values = [checks.label(t), checks.pct(raw.win)]
        for k in ("gain", "vol", "dd", "sharpe", "sortino", "es", "worst20"):
            if k in ("sharpe", "sortino"):
                values.append(f"{raw[k]:.3f} → {new[k]:.3f}")
            else:
                values.append(checks.pct(raw[k]) + " → " + checks.pct(new[k]))
        out.append("| " + " | ".join(values) + " |")
    out.extend(
        [
            "",
            "## 使用历史预算后的年度结果",
            "",
            "目标 15%，窗口 242 天。每格为胜率 / 累计收益率 / 最大收盘回撤，单位 %。持仓和已平仓历史跨年保留，年度回撤从前一年末净值计峰，原始结果见[年度表](ANNUAL.md)。",
            "",
            *columns(["2023", "2024", "2025", "2026", "全段"]),
        ]
    )
    part = all_rows[
        all_rows.target.eq(MAIN[0]) & all_rows.window.eq(MAIN[1])
    ].set_index(["tag", "year"])
    for t in order:
        cells = [checks.triple(part.loc[t, y]) for y in (2023, 2024, 2025, 2026, 0)]
        out.append("| " + " | ".join([checks.label(t), *cells]) + " |")
    out.extend(
        [
            "",
            "## 改变记忆长度和目标",
            "",
            "列名为目标波动和历史天数。每格为累计收益率 % / 实际年化波动 % / 夏普。三种窗口均从第 121 日后首次全空起才有可能留现。持仓期间不改预算，当期风险可能持续超过目标。",
            "",
            *columns([f"{v:.0%} · {n}" for v, n in SCENARIOS]),
        ]
    )
    for t in order:
        values = [checks.label(t)]
        for v, n in SCENARIOS:
            r = full.loc[v, n, t]
            values.append(
                f"{checks.pct(r.gain)} / {checks.pct(r.vol)} / {r.sharpe:.3f}"
            )
        out.append("| " + " | ".join(values) + " |")
    out.extend(
        [
            "",
            "[复算](reserve.py)采用逐日和按空仓期分段的两种计算，比较 17 个账户的 6 组设定及每组 9 个截断前缀。原始日账按存档精度读取，程序同时核对现金、份额、跨年复利、原始统计和逐笔胜负总数。",
        ]
    )
    return "\n".join(out) + "\n"
