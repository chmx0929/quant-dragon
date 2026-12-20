"""把主段逐笔报价、观察时点、风险档位和净值贡献联在一起。只读底层原料。"""

from __future__ import annotations

from collections import defaultdict, deque
import math
from statistics import fmean
import numpy as np
import pandas as pd

from research.regime_v4_20261219.panel import restore
from .config import HERE, table
from .paper_check import today_bar, premove
from . import paper


def close_enough(a, b):
    np.testing.assert_allclose(a, b, rtol=2e-9, atol=2e-10)


def market(p, i):
    a = []
    for k in range(i - 2, i + 1):
        good = p.valid[k] & np.isfinite(p.f[k, :, 7])
        a.append((int((good & (p.f[k, :, 0] < -5)).sum()), int(good.sum())))
    return fmean(x / y for x, y in a), paper.mild(a)


def replay(p, arr, i, j, leader, fill, tag, allow):
    # 候选和基准都从同一天成交起步，各自等到真正穿价才平仓。
    limit, price = fill
    cost = peak = price * p.arrays["factor"][i, j] / 100
    why = ""
    origin = -1
    seen = []
    for k in range(i, len(p.days)):
        b = today_bar(p, k, j)
        if why:
            ask = paper.sell_limit(allow, k - origin, b.ref, b.floor, b.ceiling)
            paid = paper.exit_price(b, ask)
            day = int(p.days[k])
            row = arr.loc[tag, day]
            close_enough(
                [ask, paid or 0, b.ref, b.opening, b.high, b.low, int(b.proof)],
                [row.ask, row.filled, row.ref, row.op, row.high, row.low, row.verified],
            )
            seen.append((day, ask, paid or 0))
            if paid:
                close_enough(paid * b.factor / 100 / cost - 1, row.stock)
                assert day == row.sell and p.days[origin] == row.trigger and i < k
                return why, origin, seen
        peak = max(peak, b.mark)
        if not why:
            why = paper.trigger(leader, k - i + 1, b.mark, peak)
            if why:
                origin = k
    raise AssertionError("缺少成交证据")


def evidence():
    assert __debug__
    p = restore(False)
    all_trades = table("single_trades")
    trades = all_trades[all_trades.start.eq(20200101)].set_index(["signal", "tag"])
    detail = table("single_contributions")
    parts = detail[detail.tag.eq("hybrid")].set_index("signal")
    states = table("paper_signals").set_index("day")
    groups = table("peer_states")
    groups = groups[groups.signal >= 20170101].sort_values("day")
    quotes = table("reoffer_orders")
    quotes = quotes[quotes.start.eq(20200101) & quotes.tag.isin(["v4", "raise"])].copy()
    quotes["model"] = quotes.tag.replace({"raise": "hybrid"})
    records = quotes.merge(
        trades[["sell", "trigger", "stock"]]
        .reset_index()
        .rename(columns={"tag": "model"}),
        on=["signal", "model"],
        validate="many_to_one",
    )
    records = records.set_index(["signal", "tag", "day"]).sort_index()
    positions = {k: i for i, k in enumerate(p.codes)}
    track = defaultdict(lambda: deque(maxlen=12))
    rows = []
    for t, m in parts.sort_index().iterrows():
        old = trades.loc[t, "v4"]
        new = trades.loc[t, "hybrid"]
        assert new.code == old.code == m.code and m.buy == old.buy == new.buy
        item = states.loc[t]
        # drivers 逐笔表按分支数组下标编码，0 为领涨、1 为突破。paper 使用是否领涨。
        side = m.leg == 0
        j = positions[m.code]
        i = p.days.searchsorted(t)
        assert p.days[i] == t and p.days[i + 1] == new.buy
        observation = groups[groups.day <= t].tail(20)
        assert len(observation) == 20 and observation.day.max() <= t
        assert (
            (
                p.days.searchsorted(observation.day)
                - p.days.searchsorted(observation.signal)
            )
            == 12
        ).all()
        score = observation.symmetric.mean()
        close_enough(score, item.score)
        assert (score > 0) == item.enabled
        activity = premove(p, i, j)
        if activity is not None:
            close_enough(activity, item.atr)
        b = today_bar(p, i + 1, j)
        bid, paid = paper.entry(side, b)
        close_enough(paid / 100.0, new.entry)
        bp = paper.budget_bp(track["hybrid", side], activity, item.enabled)
        ref = paper.budget_bp(track["v4", side], activity, False)
        close_enough(
            [ref * paid / bid, bp * paid / bid, bp],
            10000 * np.array([old.committed, new.committed, m.reserved]),
        )
        trigger = p.days.searchsorted(new.trigger)
        rate, ok = market(p, trigger)
        reason0, origin0, base = replay(
            p, records.loc[t], i + 1, j, side, (bid, paid), "v4", False
        )
        allowed = reason0 == "mature" and ok
        why, origin, alt = replay(
            p, records.loc[t], i + 1, j, side, (bid, paid), "raise", allowed
        )
        assert (
            allowed == new.negotiated
            and origin == origin0 == trigger
            and reason0 == why
        )
        assert len(base) == 1 and len(alt) == 1 + new.wait
        close_enough(math.log1p(new.account) - math.log1p(old.account), m.log_edge)
        exit_bar = today_bar(p, origin + 1, j)
        last = today_bar(p, origin + len(alt), j)
        saved = trades.loc[t, "R25"]
        price_part = math.log1p(saved.account) - math.log1p(old.account)
        size_part = math.log1p(new.account) - math.log1p(saved.account)
        track["v4", side].append(old.stock)
        track["hybrid", side].append(new.stock)
        rows.append(
            {
                "信号日": t,
                "股票": m.code,
                "分支": "领涨" if side else "突破",
                "买入日": new.buy,
                "买入参考价元": b.ref / 100,
                "买入限价元": bid / 100,
                "买入开盘元": b.opening / 100,
                "买入日最低元": b.low / 100,
                "买入估价元": paid / 100,
                "买入开盘证据": "主估价通过" if b.proof else "缺证",
                "振幅14日百分比": activity,
                "D20最早来源日": observation.signal.min(),
                "D20最近来源日": observation.signal.max(),
                "D20最近揭示日": observation.day.max(),
                "D20高减低百分点": score * 100,
                "D20启用": "是" if item.enabled else "否",
                "v4预留百分比": ref / 100,
                "组合预留百分比": bp / 100,
                "v4实付百分比": old.committed * 100,
                "组合实付百分比": new.committed * 100,
                "卖出触发日": new.trigger,
                "退出": "到期" if why == "mature" else "追踪退出",
                "三日跌超5比例均值百分比": 100 * rate,
                "R25提价": "是" if allowed else "否",
                "首个报卖日": base[0][0],
                "首日参考元": exit_bar.ref / 100,
                "首日开盘元": exit_bar.opening / 100,
                "首日最高元": exit_bar.high / 100,
                "首日最低元": exit_bar.low / 100,
                "首日开盘证据": "主估价通过" if exit_bar.proof else "缺证",
                "v4卖单元": base[0][1] / 100,
                "v4卖出估价元": base[0][2] / 100,
                "组合首单元": alt[0][1] / 100,
                "额外延卖天数": len(alt) - 1,
                "组合卖出日": alt[-1][0],
                "组合最终卖单元": alt[-1][1] / 100,
                "组合卖出日参考元": last.ref / 100,
                "组合卖出日开盘元": last.opening / 100,
                "组合卖出日开盘证据": "主估价通过" if last.proof else "缺证",
                "组合卖出日最低元": last.low / 100,
                "组合卖出日最高元": last.high / 100,
                "组合卖出估价元": alt[-1][2] / 100,
                "v4个股收益百分比": 100 * old.stock,
                "组合个股收益百分比": 100 * new.stock,
                "v4账户收益百分比": 100 * old.account,
                "组合账户收益百分比": 100 * new.account,
                "先调卖价对数差": price_part,
                "后调仓位对数差": size_part,
                "合计对数差": price_part + size_part,
                "v4结算后净值": old.equity * (1 + old.account),
                "组合结算后净值": new.equity * (1 + new.account),
            }
        )
    x = pd.DataFrame(rows)
    assert len(rows) == 107 and x["额外延卖天数"].sum() == 12
    close_enough(
        np.exp(x["合计对数差"].sum()),
        x["组合结算后净值"].iat[-1] / x["v4结算后净值"].iat[-1],
    )
    return x


def materialize(x):
    return x.to_csv(index=False, float_format="%.10g", lineterminator="\n")


if __name__ == "__main__":
    r = evidence()
    if (HERE / "trade_review.csv").read_text("utf-8-sig") != materialize(r):
        raise ValueError("逐笔核对不一致")
    print("主区间成交核对", len(r), "笔")
