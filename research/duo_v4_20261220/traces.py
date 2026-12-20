"""逐日慢账核验、逐笔归并和组合对数收益分摊。候选选择不使用本文件的贡献排行。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import audit, blend, execution

from . import basis as b
from . import catalog as cat


@dataclass
class Evidence:
    parts: list
    data: list
    gap: float
    clashes: int


def proof(a, rules, origin, mode, cache=None):
    """按交易日逐个拦截同股。独立的 Python 持仓表和实际委托价重放两个账户。"""
    if cache is None:
        cache = {}
    day = a.tape.day
    lo = day.searchsorted(origin)
    n = len(day) - lo
    masks = [np.zeros((len(day), 2), np.int32) for _ in rules]
    parts = [None] * len(rules)
    logs = [None] * len(rules)
    errors = []

    def run(j):
        r = rules[j]
        key = (tuple(sorted(r.items())) if isinstance(r, dict) else r, origin, mode)
        reject = masks[j].any()
        if not reject and key in cache:
            part, y, err = cache[key]
        else:
            g, y, err = audit.verify(a, r, origin, mode, shock=masks[j])
            part = blend.pack(a, g, y)
            if not reject:
                cache[key] = (part, y, err)
        parts[j] = part
        logs[j] = y
        errors.append(err)

    for arm in range(len(rules)):
        run(arm)
    count = 0
    if len(parts) > 1:
        codes = a.tape.code[lo:]
        clock = 0
        while clock < n - 1:
            blocked = []
            for side in (0, 1):
                prevent = parts[1 - side].positions[np.arange(n), codes].astype(bool)
                days = np.flatnonzero((codes >= 0) & parts[side].actual & prevent)
                for d in days:
                    if clock <= d < n - 1 and masks[side][lo + d + 1, 0] != -1:
                        blocked.append((int(d), side))
                        break
            if not blocked:
                break
            clock, arm = min(blocked)
            masks[arm][lo + clock + 1, 0] = -1
            count += 1
            run(arm)
            assert parts[arm].path.bought.iloc[clock + 1] == 0
    return Evidence(parts, logs, max(errors), count)


def shares(parts, p):
    """从另一种实现的日收益序列计算资金分配。只在双方空仓且前夜有委托时更改单位数。"""
    if len(parts) == 1:
        return np.ones((1, len(parts[0].path)))
    if p is None:
        p = {"share": 0.5, "policy": "fixed", "reset": True}
    else:
        p = vars(p)
    x, y = parts
    nav = np.stack([x.path.nav, y.path.nav])
    returns = nav / np.column_stack((np.ones(2), nav[:, :-1])) - 1
    goals = p["share"]
    first = goals[min(goals)] if isinstance(goals, dict) else goals
    u = np.array([first, 1.0 - first])
    scale = np.zeros_like(nav)
    valid = (x.path.held + y.path.held == 0) & (x.path.orders + y.path.orders > 0)
    for i, day in enumerate(x.path.index):
        scale[:, i] = u
        if valid.iloc[i] and p["reset"]:
            if p["policy"] == "fixed":
                w = (
                    goals[max(d for d in goals if d <= day)]
                    if isinstance(goals, dict)
                    else goals
                )
            elif i < 120:
                w = 0.5
            else:
                kind, duration = p["policy"].split("_")
                r = returns[:, max(i + 1 - int(duration), 0) : i + 1]
                if kind == "momentum":
                    w = 0.5 + 0.25 * np.tanh(np.log1p(r).sum(axis=1) @ [1, -1])
                elif kind == "minvar":
                    a, c = np.cov(r, ddof=0)
                    den = a[0] + c[1] - 2 * a[1]
                    w = (c[1] - a[1]) / den if den * r.shape[1] > 1e-11 else 0.5
                else:
                    norm = np.linalg.norm(
                        np.minimum(0, r)
                        if kind == "down"
                        else r - r.mean(axis=1, keepdims=True),
                        axis=1,
                    )
                    w = norm[1] / norm.sum() if norm.sum() > 1e-11 else 0.5
                w = np.clip(w, 0.25, 0.75)
            u = (u @ nav[:, i]) * np.array([w, 1.0 - w]) / nav[:, i]
    return scale


def merge(e, g, p):
    """按实际买入金额合算同批胜负。使用得到的原始买单和逐笔市值，另行验证总账。"""
    u = shares(e.parts, p)
    if p is not None:
        np.testing.assert_allclose(
            u, g[["left_units", "right_units"]].to_numpy().T, atol=1e-9, rtol=1e-10
        )
    for k in ("nav", "cash", "used", "release"):
        reconstructed = (u * np.stack([x.path[k] for x in e.parts])).sum(axis=0)
        np.testing.assert_allclose(reconstructed, g[k], atol=1.0e-9, rtol=1.0e-10)
    t = []
    lots = []
    marks = []
    decisions = []
    for j, (part, data, scale) in enumerate(zip(e.parts, e.data, u, strict=True)):
        t.append(data["tickets"].assign(arm=j))
        decisions.append(data["decisions"].assign(arm=j))
        v = part.lots.copy()
        s = scale[g.index.searchsorted(v.buy)]
        ix = v.sell > 0
        np.testing.assert_allclose(
            s[ix], scale[g.index.searchsorted(v.loc[ix, "sell"])], atol=1.0e-10
        )
        v = v.assign(arm=j, money=s * v.used, profit=s * v.used * v.stock)
        lots.append(v)
        y = part.marks.copy()
        a = scale[g.index.searchsorted(y.day)]
        for k in ("units", "start_value", "end_value", "cashflow", "pnl"):
            y[k] *= a
        marks.append(y.assign(arm=j))
    m = pd.concat(marks, ignore_index=True)
    tickets = pd.concat(t, ignore_index=True)
    trade = pd.concat(lots, ignore_index=True)
    decision = pd.concat(decisions, ignore_index=True)
    prev = g.nav.shift(fill_value=1.0)
    diff = g.nav - prev
    real = m.groupby("day").pnl.sum().reindex(g.index, fill_value=0.0)
    np.testing.assert_allclose(real, diff, atol=1e-10)
    # 各分钟和收盘已按实际成交额折算。把当日组合对数收益按逐笔损益线性分摊，零收益时取连续极限。
    v = (diff / prev).to_numpy()
    s = np.divide(np.log1p(v), v, out=np.ones(len(v)), where=v != 0) / prev.to_numpy()
    m["contribution"] = m.pnl.to_numpy() * s[g.index.searchsorted(m.day)]
    z = m.groupby(["signal", "symbol", "arm"], as_index=False).agg(
        log_part=("contribution", "sum"), actual=("pnl", "sum")
    )
    trade = trade.merge(z, on=["signal", "symbol", "arm"], validate="1:1")
    closed = trade.sell > 0
    np.testing.assert_allclose(
        trade.loc[closed, "profit"], trade.loc[closed, "actual"], atol=1e-9
    )
    assert (trade.loc[closed, "signal"] < trade.loc[closed, "buy"]).all()
    assert (trade.loc[closed, "buy"] < trade.loc[closed, "sell"]).all()
    same = trade.groupby(
        ["signal", "buy", "symbol", "name", "leg"], as_index=False
    ).agg(
        sell=("sell", "max"),
        first_exit=("sell", "min"),
        cost=("money", "sum"),
        pnl=("actual", "sum"),
        arms=("arm", "size"),
        side=("arm", "min"),
        log=("log_part", "sum"),
        extra=("add", "max"),
    )
    same.loc[same.first_exit == 0, "sell"] = 0
    same.loc[same.arms == 2, "side"] = 2
    same["return"] = same.pnl / same.cost
    same["share_log"] = same.log / np.log(g.nav.iloc[-1])
    done = same[same.sell > 0]
    assert (
        len(done) == int(g.sold.sum())
        and same.buy.is_unique
        and len(same) == int(g.bought.sum())
    )
    np.testing.assert_allclose(same.log.sum(), np.log(g.nav.iloc[-1]), atol=1e-10)
    final = (
        done.assign(won=done["return"] > 1.0e-11)
        .groupby("sell")
        .won.agg(["size", "sum"])
        .reindex(g.index, fill_value=0)
    )
    np.testing.assert_array_equal(final.to_numpy(), g[["sold", "won"]])
    live = tickets[tickets.px > 0]
    assert ((live.side == 0) == (live.age == 1)).all()
    assert (live.loc[live.side == 0, "low"] < live.loc[live.side == 0, "quote"]).all()
    assert (live.loc[live.side == 1, "high"] > live.loc[live.side == 1, "quote"]).all()
    assert ((live.px >= live.low) & (live.px <= live.high)).all()
    return dict(orders=tickets, parts=trade, marks=m, deals=same, decisions=decision)


def stats(a, g, d, e):
    trades = d["parts"]
    grouped = d["deals"]
    t = d["orders"]
    lot = trades[trades.sell > 0]
    row = dict(
        small_error=e.gap,
        blocked=e.clashes,
        parts=len(lot),
        raw_win=(lot.stock > 1e-11).mean(),
        merged_win=g.won.sum() / max(1, g.sold.sum()),
        shared=int((grouped.arms == 2).sum()),
        split_exit=int((grouped.sell != grouped.first_exit).sum()),
        total_log=grouped.log.sum(),
    )
    for n in (1, 2, 3, 5, 10):
        row["top" + str(n)] = grouped.nlargest(n, "log").share_log.sum()
    for j in (0, 1, 2):
        d0 = grouped[grouped.side == j]
        row.update({f"only{j}": len(d0), f"log{j}": d0.log.sum()})
    for side, label in enumerate(("buy", "sell")):
        x = t[t.side == side]
        v = x[x.px > 0]
        row.update(
            {
                label + "_sent": len(x),
                label + "_fill": len(v),
                label + "_direct": int(v.direct.sum()),
                label + "_proxy": int((v.opening & ~v.direct).sum()),
                label + "_during": int((~v.opening).sum()),
                label + "_thin": int((~v.opening & (v.depth < 5)).sum()),
                label + "_missing": int((~v.minute_ok).sum()),
            }
        )
    if len(e.parts) == 2:
        x, y = e.parts
        r = x.path.nav.pct_change().fillna(x.path.nav - 1.0)
        t = y.path.nav.pct_change().fillna(y.path.nav - 1.0)
        active = (r != 0) | (t != 0)
        row["daily_corr"] = r.corr(t)
        row["active_corr"] = r[active].corr(t[active])
        row["exact_days"] = int((np.abs(r - t) < 1e-11).sum())
    return dict(**row, **execution.intraday(a, g, d["marks"]))


def detail(a, q, opts, paths):
    output = {}
    diag = []
    cache = {}
    for tag in cat.PROBES:
        g = paths[tag]
        e = proof(a, cat.parts(tag, q, opts), b.G, "matched", cache)
        d = merge(e, g, opts.get(tag))
        diag.append(dict(tag=tag, **stats(a, g, d, e)))
        for k, x in d.items():
            output.setdefault(k, []).append(x.assign(tag=tag))
    return {
        **{k: pd.concat(v, ignore_index=True) for k, v in output.items()},
        "diagnostics": pd.DataFrame(diag),
    }
