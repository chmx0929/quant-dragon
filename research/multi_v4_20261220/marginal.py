"""按实际补充买入日逐个撤单，枚举全部子集。只用于归因，交易规则看不到这些日期。"""

from __future__ import annotations

from math import comb

import numpy as np
import pandas as pd

from .blend import align, combine
from .engine import clock, walk
from .metrics import measure
from .universe import G

LEFT, RIGHT = "MixAll", "MixSolo"
KEY = LEFT + "+" + RIGHT


def components(a, q, paths):
    # 对照以合并后的组合净值为分母，保留原成交股价与资金份额，再与逐日账逐分钱流核对。
    x, y, conflicts = align(a, q, LEFT, RIGHT, G, "matched")
    assert not conflicts
    g, z, weights = combine(x, y, 0.5, True)
    orders = []
    requests = []
    prev = g.nav.shift(fill_value=1)
    for tag, p, h in zip((LEFT, RIGHT), (x, y), weights, strict=True):
        d = p.lots.copy()
        assert d.sell.gt(d.buy).all() and d.signal.lt(d.buy).all()
        loc = g.index.searchsorted(d.buy)
        assert (g.index[loc - 1] == d.signal).all()
        d["scale"] = h[loc]
        d["budget_amount"] = d.amount * h[loc]
        d["cost_amount"] = d.used * h[loc]
        d["weight_total"] = d.cost_amount.to_numpy() / prev.to_numpy()[loc]
        d["budget_total"] = d.budget_amount.to_numpy() / prev.to_numpy()[loc]
        d["proceeds"] = d.cost_amount * (1 + d.stock)
        d["leg_id"] = tag
        d["position"] = np.where(d["add"], "补充", "主仓")
        orders.append(d)
        b = paths[paths.tag == tag].copy()
        assert len(b[b.px > 0]) == 2 * len(d)
        for side, key, val, px in [
            (0, "buy", "bid", "paid"),
            (1, "sell", "ask", "exit_price"),
        ]:
            left = b[(b.side == side) & (b.px > 0)]
            w = left.merge(d, on=["signal", "symbol"], validate="1:1")
            assert len(w) == len(d)
            assert (
                w.day.eq(w[key]).all()
                and w.px.eq(w[px]).all()
                and w.quote.eq(w[val]).all()
            )
        requests.append(b)
    lots = pd.concat(orders, ignore_index=True).sort_values(["buy", "leg_id"])
    for day, col, raw in (
        ("buy", "cost_amount", "used"),
        ("sell", "proceeds", "release"),
    ):
        np.testing.assert_allclose(
            lots.groupby(day)[col].sum().reindex(g.index, fill_value=0),
            g[raw],
            atol=1e-10,
        )
    budget = lots.groupby("buy").budget_amount.sum().reindex(g.index, fill_value=0)
    assert (budget <= g.cash.shift(fill_value=1) + 1e-10).all()
    assert (lots["weight_total"] <= lots["budget_total"] + 1e-10).all()
    cols = (
        "leg_id position signal name symbol leg buy sell bid paid ask exit_price reserved "
        "budget_total weight_total cost_amount proceeds stock reason trigger delays"
    ).split()
    refs = pd.concat(requests).sort_values(["day", "side", "tag"])
    assert refs.groupby(["day", "symbol"]).side.nunique().max() == 1
    # 统计哪些同股委托拆开报价，不能把同一开盘当作两个有利的成交价。
    for _, u in refs[refs.opening & (refs.px > 0)].groupby(["day", "symbol", "side"]):
        assert u.px.nunique() == 1
    return dict(order_legs=lots[cols], order_quotes=refs), g, x, y


def portfolios(a, q, parent, x, y, allow_replacements):
    t = a.tape
    lo, hi = t.day.searchsorted(G), len(t.day)
    prices = x.lots[x.lots["add"]].sort_values("buy").reset_index(drop=True)
    n = len(prices)
    assert n == 12 and not (x.lots.sell == 0).any()
    original = measure(parent)
    other = combine(*align(a, q, "Base_" + LEFT, RIGHT, G, "matched")[:2], 0.5, True)[0]
    reference = measure(other)
    days = t.day.searchsorted(prices.buy)
    assert (t.day[days] == prices.buy).all()
    s = np.zeros((len(t.day), 2), np.int32)
    # 右侧保持原订单。逐个子集断言，无委托因对方已有同股而改变。
    a1 = clock(t, q[LEFT])
    b = walk(t, *clock(t, q[RIGHT]), lo, hi, 0, s, 3)[1]
    np.testing.assert_allclose(b[:, 0], y.path.nav, atol=1e-11)
    masks = np.arange(1 << n)
    keep = (masks[:, None] & (1 << np.arange(n))) > 0
    runs = []
    original_main = (x.path.bought - x.path.added).to_numpy()
    if not allow_replacements:
        # 只做事后归因。保持历史主仓买入，关闭其他所有原路径外买入。
        s[lo:, 0] = np.where(original_main, 0, -1)
    for mask, permit in enumerate(keep):
        s[days, 0] = np.where(permit, 0, -1)
        c = walk(t, *a1, lo, hi, 0, s, 3)[1]
        assert not (np.any(c[:, 6] * b[:, 20]) or np.any(b[:, 6] * c[:, 20]))
        assert np.array_equal(c[:, 7] - c[:, 13], original_main)
        taken = np.flatnonzero(c[:, 13]) + lo
        others = np.setdiff1d(taken, days[permit])
        assert np.isin(days[permit], taken).all()
        assert allow_replacements or len(others) == 0
        # 使用共同空仓后的下一次委托日作分段，段内持有两侧，重新计算现金和真实净值。
        cut = np.flatnonzero((c[:, 5] + b[:, 5] == 0) & (c[:, 6] + b[:, 6] > 0))
        prev = np.r_[
            1.0,
            (
                (
                    c[cut, 0] / np.r_[1.0, c[cut[:-1], 0]]
                    + b[cut, 0] / np.r_[1.0, b[cut[:-1], 0]]
                )
                * 0.5
            ).cumprod(),
        ]
        k = np.searchsorted(cut, np.arange(len(c)), side="left")
        la = 0.5 * prev[k] / np.r_[1.0, c[cut, 0]][k]
        lb = 0.5 * prev[k] / np.r_[1.0, b[cut, 0]][k]
        wealth = c[:, 0] * la + b[:, 0] * lb
        cash = c[:, 1] * la + b[:, 1] * lb
        assert np.all(c[:, 10] * la + b[:, 10] * lb <= np.r_[1.0, cash[:-1]] + 1e-10)
        daily = wealth / np.r_[1.0, wealth[:-1]] - 1
        vol = daily.std(ddof=1) * np.sqrt(242)
        if mask == len(keep) - 1 or (not mask and not allow_replacements):
            expected = parent if mask else other
            np.testing.assert_allclose(wealth, expected.nav, atol=1e-10)
            np.testing.assert_allclose(cash, expected.cash, atol=1e-10)
        runs.append(
            dict(
                mask=mask,
                selected=int(permit.sum()),
                extra=len(taken),
                substitutes="|".join(map(str, t.day[others])),
                gain=wealth[-1] - 1,
                log=np.log(wealth[-1]),
                vol=vol,
                sharpe=daily.mean() * 242 / vol,
                dd=(1 - wealth / np.maximum.accumulate(np.maximum(wealth, 1))).max(),
            )
        )
    z = pd.DataFrame(runs)
    for col in ("gain", "dd", "vol", "sharpe"):
        np.testing.assert_allclose(z[col].iloc[-1], original[col], atol=1e-10)
        if not allow_replacements:
            np.testing.assert_allclose(z[col].iloc[0], reference[col], atol=1e-10)
    detail = []
    for i, row in enumerate(prices.itertuples()):
        off = masks[~keep[:, i]]
        # 对其余 n-1 笔的每个数量等权，各数量中每个子集等权，等价于遍历 n! 种顺序。
        weights = np.array(
            [1 / (n * comb(n - 1, int(k))) for k in z.selected.to_numpy()[off]]
        )
        assert np.isclose(weights.sum(), 1.0)
        effect = {}
        for col in ("log", "sharpe", "dd"):
            v = z[col].to_numpy()
            effect[col] = (v[off + (1 << i)] - v[off]) @ weights
        r = z.iloc[-1 - (1 << i)]
        detail.append(
            dict(
                bit=i,
                buy=row.buy,
                sell=row.sell,
                name=row.name,
                symbol=row.symbol,
                stock=row.stock,
                **effect,
                miss_gain=r.gain,
                miss_dd=r.dd,
                miss_sharpe=r.sharpe,
            )
        )
    e = pd.DataFrame(detail)
    for col in ("log", "sharpe", "dd"):
        assert abs(e[col].sum() - (z[col].iat[-1] - z[col].iat[0])) < 1e-10
    top = []
    for col in ("log", "sharpe"):
        for j in range(n + 1):
            h = e.nlargest(j, col)
            r = z.iloc[-1 - sum(1 << i for i in h.bit)]
            top.append(dict(rank=col, miss=j, names="|".join(h.name), **r.to_dict()))
    return dict(subsets=z, incremental=e, absent=pd.DataFrame(top))


def run(a, q, paths):
    result, g, x, y = components(a, q, paths)
    variants = {
        m: portfolios(a, q, g, x, y, m == "natural") for m in ("fixed", "natural")
    }
    for key in variants["fixed"]:
        result[key] = pd.concat(
            [v[key].assign(channel=k) for k, v in variants.items()], ignore_index=True
        )
    return result
