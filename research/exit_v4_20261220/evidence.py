"""复核晨间代理和分钟路径。分批日按实际未卖股数与各张不同卖单同步重建。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import execution, metrics

from . import accounts as ac


def pieces(env, g, path, tickets):
    orders = defaultdict(list)
    fills = tickets[tickets.px > 0]
    for row in fills.itertuples():
        orders[row.wallet, row.day, row.signal].append(row)
    ids = {name: c for c, name in enumerate(env.a.names)}
    records = []
    cash = defaultdict(float)
    for x in path.itertuples():
        c = ids[x.symbol]
        i = env.t.day.searchsorted(x.day)
        row = env.t.bars[i, c]
        block = orders.pop((x.wallet, x.day, x.signal), [])
        base = x.quantity * row[7] * 0.01
        if x.used:
            assert len(block) == 1 and block[0].action == "buy"
            pieces = [(1.0, block[0])]
        else:
            pieces = [(r.ratio, r) for r in block]
            if x.remaining > 0:
                pieces.append((x.remaining, None))
            assert all(r.action == "sell" for r in block)
        total = sum(v for v, _ in pieces)
        assert 0.0 < total <= 1.0 + 1.0e-10
        for frac, deal in pieces:
            sell = bool(deal and not x.used)
            buy = bool(x.used)
            px = deal.px if deal else 0
            if deal:
                cash[x.day] += (-1 if buy else 1) * px * frac * base
            records.append(
                dict(
                    day=x.day,
                    c=c,
                    symbol=x.symbol,
                    units=x.quantity * frac,
                    px=px,
                    quote=deal.quote if deal else 0,
                    opening=deal.opening if deal else False,
                    buy=buy,
                    sell=sell,
                    start_value=x.carried * frac / total,
                    end_value=0.0 if sell else x.value,
                )
            )
    assert not orders
    np.testing.assert_allclose(
        pd.Series(cash).reindex(g.index, fill_value=0), g.release - g.used, atol=1.0e-9
    )
    return pd.DataFrame(records)


def intraday(env, g, proof):
    table = pieces(env, g, proof["marks"], proof["orders"])
    r = execution.intraday(env.a, g, table)
    assert (
        r["close_dd"] <= r["minute_dd"] + 1.0e-9
        and r["minute_dd"] <= r["worst_dd"] + 1.0e-9
    )
    return r


def depth(proof):
    t = proof["orders"].copy()
    rows = []
    for (action, bucket), g in t.groupby(
        ["action", np.where(t.day < ac.RECENT, "early", "direct")]
    ):
        live = g[g.px > 0]
        pen = live[~live.opening]
        n = live.groupby(["day", "symbol", "quote", "px"]).size()
        rows.append(
            dict(
                action=action,
                period=bucket,
                orders=len(g),
                failed=int((g.px == 0).sum()),
                filled=len(live),
                blocks=len(n),
                coincident=int((n - 1).sum()),
                direct=int(live.direct.sum()),
                proxy=int((live.opening & ~live.direct).sum()),
                intraday=len(pen),
                thin=int(pen.depth.between(0, 4).sum()),
                deep=int((pen.depth >= 5).sum()),
                unknown=int((pen.depth < 0).sum()),
                same_only=int(
                    (g.low == g.quote).sum()
                    if action == "buy"
                    else (g.high == g.quote).sum()
                ),
                missing=int((live.depth < 0).sum()),
            )
        )
    return rows


def proxy(env, kind):
    """保留真实日线参考、收盘和波动，变更只供撮合估值。主段内逐只排除买卖方向会混同的行。"""
    t = env.t
    v = t.bars.copy()
    entries = np.flatnonzero((t.code >= 0) & (t.day >= ac.START) & (t.day < ac.RECENT))
    used = set()
    for s in entries:
        c = t.code[s]
        assert not np.any(t.code[max(0, s - 17) : s] == c)
        for i in range(s + 1, min(len(t.day), s + 18)):
            if t.day[i] >= ac.RECENT:
                break
            assert (i, c) not in used
            used.add((i, c))
            bar = v[i, c]
            if not bar[12]:
                continue
            trace = env.a.raw.get(f"{env.a.names[c]}_{t.day[i]}")
            if trace is None or kind == "remove":
                bar[12] = 0.0
                continue
            first = trace[0]
            buy = i == s + 1
            if (kind == "one" and first[2] != first[3]) or not first[3] <= bar[
                1
            ] <= first[2]:
                bar[12] = 0.0
                continue
            # 选较不利的一侧。原本未穿价的一方不会因换价得到更好的估值。
            op = first[2] if buy else first[3]
            if not buy and not bar[10] and op != bar[1]:
                bar[12] = 0.0
            elif bar[6] <= op <= bar[5]:
                bar[1] = op
            else:
                bar[12] = 0.0
    # 缺证的早期极长延卖按不利价。报价历史与 ATR 都应来自原始行情。
    idx = np.flatnonzero((t.day >= ac.START) & (t.day < ac.RECENT))
    allowed = np.zeros(v.shape[:2], bool)
    if used:
        ii, jj = zip(*used, strict=True)
        allowed[ii, jj] = True
    v[idx, :, 12] *= allowed[idx]
    new = replace(
        env, t=t._replace(bars=v), a=replace(env.a, tape=env.a.tape._replace(bars=v))
    )
    new.tr = env.tr
    new.policy = env.policy
    return new


def proxy_table(env, tags):
    out = []
    for kind in ("remove", "first", "one"):
        other = proxy(env, kind)
        for tag in tags:
            g = other.view(tag)
            if kind == "remove":
                actual = env.view(tag, mode="direct")
                np.testing.assert_allclose(
                    g[ac.reports.DAILY], actual[ac.reports.DAILY], atol=1.0e-9
                )
            out.append(dict(tag=tag, proxy=kind, **metrics.measure(g)))
    return pd.DataFrame(out)
