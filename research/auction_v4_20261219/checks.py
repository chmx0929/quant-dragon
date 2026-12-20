"""只读检查纸面规则的边界、逐笔现金、年报和研究文件完整性。"""

from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import replace
import math

import numpy as np
import pandas as pd

from . import paper
from .config import HERE, filehash, table


def reject(f):
    try:
        f()
    except (ValueError, KeyError):
        return
    raise AssertionError("非法状态没有被拒绝")


def rules():
    v = paper.Bar(
        ref=1000,
        opening=996,
        high=1040,
        low=993,
        close=1010,
        ceiling=1100,
        floor=900,
        factor=1.0,
        mark=10.1,
        allowed=True,
        sale=True,
        valid=True,
        proof=True,
    )
    assert paper.buy_limit(True, 1000, 900, 1100) == 994
    assert paper.buy_limit(False, 1000, 900, 1100) == 999
    assert paper.buy_limit(True, 1001, 901, 1101) == 995
    for ref in range(100, 30000):
        lower = round(0.9 * ref)
        upper = round(1.1 * ref)
        for leader, cap in ((True, 9950), (False, 10000)):
            x = paper.buy_limit(leader, ref, lower, upper)
            assert lower <= x < upper and x * 10000 < cap * ref <= (x + 1) * 10000
        ask = paper.sell_limit(True, 1, ref, lower, upper)
        assert lower <= ask < upper and (ask - 1) * 10000 < 10025 * ref <= ask * 10000
    assert paper.sell_limit(True, 1, 1000, 900, 1100) == 1003
    assert paper.sell_limit(True, 2, 1200, 1080, 1320) == 1203
    assert paper.sell_limit(True, 3, 1200, 1080, 1320) == 1080
    assert paper.sell_limit(False, 1, 1000, 900, 1100) == 900
    assert paper.sell_limit(True, 1, 1000, 900, 1002) == 1001
    assert paper.sell_limit(True, 1, 1000, 1000, 1001) is None
    reject(lambda: paper.sell_limit(True, 0, 1000, 900, 1100))
    assert paper.entry(True, v) == (994, 994)
    assert paper.entry(True, replace(v, low=994)) is None
    assert paper.entry(True, replace(v, allowed=False)) is None
    no = replace(v, opening=992, low=990, proof=False)
    assert paper.entry(True, no) == (994, 994)
    assert paper.entry(True, no, observation=True) == (994, 992)
    assert paper.exit_price(v, 1040) is None
    assert paper.exit_price(v, 1003) == 1003
    assert paper.exit_price(no, 900) == 990
    limit = replace(v, low=900, high=900, opening=900, close=900, sale=False)
    assert paper.exit_price(limit, 900) is None
    assert paper.exit_price(replace(limit, high=901), 900) == 900
    assert paper.exit_price(replace(limit, high=901, valid=False), 900) is None
    assert paper.exit_price(replace(v, opening=0, high=0, low=0), 900) is None
    assert paper.trigger(False, 4, 90, 100) == "mature"
    assert paper.trigger(False, 1, 97, 100) == "trail"
    assert not paper.trigger(False, 2, 97.01, 100)
    assert not paper.trigger(True, 5, 1, 100)
    assert paper.trigger(True, 6, 97, 100) == "mature"
    assert not paper.mild([(1, 100), (3, 100), (2, 100)])
    assert paper.mild([(0, 20), (1, 100), (3, 100)])
    assert not paper.mild([(1, 10), (0, 1000), (0, 1000)])
    assert not paper.mild([(0, 100)])
    reject(lambda: paper.mild([(0, 100), (0, 100), (0, 0)]))
    assert paper.atr([(1000, 1000, 1020, 980, 1000)] * 14) == 4.0
    assert paper.atr([(1000, 1030, 1050, 1020, 1040)] * 14) == 5.0
    assert paper.atr([(1000, 1000, 1020, 980, 1000)] * 13) is None
    assert paper.atr([(1000, 0, 1020, 980, 1000)] * 14) is None
    assert paper.budget_bp([], 2.0, True) == 3750
    assert paper.budget_bp([], 4.0, True) == 5000
    assert paper.budget_bp([], 6.0, True) == 6250
    assert paper.budget_bp([], math.nan, True) == 5000
    assert paper.budget_bp([], 10.0, False) == 5000
    assert paper.budget_bp([], 6.0, True, True) == 5938
    assert paper.budget_bp([-0.1] * 11, 8.0, True) == 6250
    assert paper.budget_bp(deque([-0.1] * 12), 8.0, True) == 3125
    assert paper.budget_bp([-0.1] + [0.0] * 12, 8.0, True) == 6250
    reject(lambda: paper.budget_bp(None, 4.0, False))
    reject(lambda: paper.budget_bp([-1.0], 4.0, False))
    reject(lambda: paper.budget_bp([math.nan], 4.0, False))
    return v


def observer(v):
    assert paper.tail_group(1, True, [(j, 2.0) for j in range(7)]) is None
    assert (
        paper.tail_group(1, True, [(j, j * 1.0) for j in range(5)] + [(5, None)])
        is None
    )
    reject(lambda: paper.tail_group(1, True, [(1, j) for j in range(6)]))
    sample = paper.tail_group(
        1, True, list(enumerate((1.0, 1.0, 1.0, 2.0, 3.0, 3.0, 3.0)))
    )
    assert len(sample.stocks) == 6 and sum(s.high for s in sample.stocks) == 3
    f = paper.Feedback()
    f.scores.extend([0.0] * 19)
    assert not f.enabled
    assert not f.close(1, 0, None, sample)
    before = deepcopy(f)
    reject(lambda: f.close(2, 1, {0: v}.__getitem__))
    assert before == f
    reject(lambda: f.close(2, 0, lambda j: v))
    assert before == f
    # 同样买入，在持有第六日收盘才到期。高组第七天卖出价较高，整批仍须等到第十二天。
    for day in range(2, 13):

        def quotes(j):
            if day <= 7:
                return v
            return replace(v, opening=1030 if j >= 4 else 996)

        assert not f.close(day, day - 1, quotes)
        assert not f.enabled
        if day == 7:
            assert all(s.due and not s.done for s in f.batches[0].stocks)
        if day == 8:
            assert all(s.done for s in f.batches[0].stocks)
    z = f.close(13, 12, None)
    assert f.enabled and not f.batches and len(z) == 1
    assert z[0][0] == 1 and z[0][2] == 7 and abs(z[0][1] - 34 / 994) < 1e-12
    f.scores = deque([0.0] * 20, maxlen=20)
    assert not f.enabled
    # 第一天触发追踪退出也不允许卖出。随后跌停持续，观察到期只计盯市值。
    s = paper.ShadowStock("B", False, True)
    s.settle(1, replace(v, low=940, close=940, mark=9.4))
    assert s.due and not s.done and s.value < 0
    down = replace(v, opening=900, high=900, low=900, close=900, mark=9.0, sale=False)
    for age in range(2, 13):
        s.settle(age, down)
    assert not s.done and abs(s.value - (900 - 996) / 999) < 1e-12


def nav_check():
    # 用逐笔与每日净值各自重求收益，再按卖出年核胜率，收盘峰值用上年末作初值。
    total = table("single")
    matched = total[total["mode"].eq("matched")].set_index(["start", "tag"])
    yearly = table("single_year").set_index(["start", "tag", "year"])
    deals = table("single_trades")
    daily = table("single_nav")
    count = years = 0
    for (s, tag), trades in deals.groupby(["start", "tag"]):
        q = daily[daily.start == s]
        assert q.day.is_monotonic_increasing and q.day.is_unique
        v = q[tag].to_numpy()
        f = matched.loc[s, tag]
        assert (trades.buy > trades.signal).all() and (trades.sell > trades.buy).all()
        assert (trades.trigger >= trades.buy).all() and (
            trades.trigger < trades.sell
        ).all()
        assert (trades.sell.to_numpy()[:-1] <= trades.signal.to_numpy()[1:]).all()
        # committed 是实付额占买前净值的比例，spent 和 equity 是初始净值单位金额。
        assert (trades.committed > 0).all() and (
            trades.committed <= 0.625 + 1e-10
        ).all()
        assert (trades.spent <= trades.equity + 1e-10).all()
        np.testing.assert_allclose(
            trades.spent / trades.equity, trades.committed, rtol=1e-9
        )
        np.testing.assert_allclose(
            trades.account, (trades.received - trades.spent) / trades.equity, atol=1e-10
        )
        assert len(trades) == f.n and (trades.stock > paper.EPS).sum() == f.w
        np.testing.assert_allclose(
            np.prod(trades.account + 1), v[-1], atol=1e-10, rtol=1e-9
        )
        np.testing.assert_allclose(
            [v[-1] - 1, (1 - v / np.maximum.accumulate(np.maximum(v, 1.0))).max()],
            [f.gain, f.dd],
            rtol=1e-9,
            atol=1e-10,
        )
        close = 1.0
        for year, h in q.groupby(q.day // 10000):
            y = yearly.loc[s, tag, year]
            vals = np.r_[close, h[tag].to_numpy()]
            t = trades[trades.sell // 10000 == year]
            assert len(t) == y.n and (t.stock > paper.EPS).sum() == y.w
            np.testing.assert_allclose(
                [vals[-1] / close - 1, (1 - vals / np.maximum.accumulate(vals)).max()],
                [y.gain, y.dd],
                rtol=1e-9,
                atol=1e-10,
            )
            close = vals[-1]
            years += 1
        count += 1
    print("逐笔与年度", count, years)
    independent = table("paper_validation")
    assert len(independent) == 48 and independent.error.max() < 1e-9
    for i in independent.itertuples():
        f = matched.loc[i.start, i.tag]
        np.testing.assert_allclose(
            [i.gain, i.dd], [f.gain, f.dd], rtol=1e-10, atol=1e-10
        )
    ref = table("alignment")
    assert len(ref) == 42 and ref.maxerror.max() < 1e-10
    m = table("peer_membership")
    assert len(m) == 320 and m.different.sum() == 0 and (m.raw == m.saved).all()
    rebuilt = table("peer_rebuild")
    assert len(rebuilt) == 1962 and rebuilt.differences.sum() == 0
    assert (rebuilt.day > rebuilt.graph_end).all()
    directory = HERE / "challenge"
    trials = pd.read_csv(directory / "trials.csv")
    assert len(trials) == 648 and trials.paths.max() == 1024
    y = pd.read_csv(directory / "swaps.csv")
    for row in y[y.swap == 0].itertuples():
        f = total[
            (total.start == row.start)
            & total.tag.eq(row.tag)
            & total["mode"].eq(row.mode)
        ].iloc[0]
        np.testing.assert_allclose(
            [row.nav - 1, row.dd, row.win], [f.gain, f.dd, f.win], rtol=1e-9
        )
    groups = pd.read_csv(directory / "groups.csv")
    raw = groups[
        (groups.scene == "all")
        & (groups.kind == "top")
        & (groups.lag == 5)
        & (groups.branch == "all")
    ]
    assert len(raw) == 18
    for _, q in raw.groupby("start"):
        h = q.set_index("cluster")
        assert h.loc[0, "n"] == h.loc[1, "n"] + h.loc[-1, "n"]
    print(
        "独立路径",
        len(independent),
        "账户日",
        independent.n.sum(),
        "最大误差",
        independent.error.max(),
    )


def combined():
    def read(name):
        return pd.read_csv(HERE / "combined" / (name + ".csv"))

    full = read("summary")
    core = full[full["mode"] == "matched"].set_index(["start", "tag"])
    annual = read("annual")
    trades = read("trades")
    daily = read("daily")
    for (s, tag), f in annual.groupby(["start", "tag"]):
        ref = core.loc[s, tag]
        assert f.n.sum() == ref.n and f.w.sum() == ref.w
        np.testing.assert_allclose((1 + f.gain).prod() - 1, ref.gain, rtol=1e-9)
    for (s, tag), f in trades.groupby(["start", "tag"]):
        ref = core.loc[s, tag]
        assert len(f) == ref.n and (f.stock > paper.EPS).sum() == ref.w
        assert (f.sell > f.buy).all() and (f.buy > f.signal).all()
        np.testing.assert_allclose((1 + f.account).prod() - 1, ref.gain, rtol=1e-9)
        if tag in ("v4", "hybrid", "L50_hybrid"):
            y = daily[daily.start == s]
            z = y[tag + "_nav"].to_numpy()
            np.testing.assert_allclose(
                [z[-1] - 1, (1 - z / np.maximum.accumulate(np.maximum(z, 1))).max()],
                [ref.gain, ref.dd],
                rtol=1e-9,
            )
            assert y[tag + "_sold"].sum() == ref.n and y[tag + "_win"].sum() == ref.w
    m = read("minutes")
    assert len(m) == 364
    for s, v in m.groupby("start"):
        for n, tag in ((0, "hybrid"), (50, "L50_hybrid")):
            one = v[(v.discount == n) & (v.kind == "plain")].iloc[0]
            ref = core.loc[s, tag]
            np.testing.assert_allclose(
                [one.gain, one.dd, one.win], [ref.gain, ref.dd, ref.win], rtol=1e-9
            )
    proof = read("proof")
    for n, cnt in ((0, 6), (50, 3)):
        q = proof[
            (proof.day == 20250520)
            & (proof.kind == "plain")
            & (proof.discount == n)
            & (proof.code == "601579.SH")
        ]
        assert len(q) == 2 and (q.bars == cnt).all() and (q.extra > 0).all()
    print("交叉对照", len(full), "行，分钟压力", len(m), "行")


def files():
    return sorted(
        p
        for folder in (HERE, HERE / "results", HERE / "challenge", HERE / "combined")
        for p in folder.iterdir()
        if p.is_file() and p.suffix in (".py", ".csv", ".json", ".md")
    )


def manifest():
    return "".join(
        f"{filehash(p)}  {p.relative_to(HERE).as_posix()}\n" for p in files()
    )


def main():
    if not __debug__:
        raise RuntimeError("需启用断言")
    expected = (HERE / "MANIFEST.sha256").read_text(encoding="utf8")
    if manifest() != expected:
        raise ValueError("文件或摘要不符，应核对差异，不能直接更新摘要")
    observer(rules())
    nav_check()
    combined()
    print("规则与文件核对通过", len(files()))


if __name__ == "__main__":
    main()
