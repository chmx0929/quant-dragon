"""逐笔证据、冲突与组合分钟路径。同步按相同分钟聚合，不能把两只股的不同时点简单相加。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

from .audit import verify
from .universe import MAIN, OLD, PRIOR, G


def intraday(a, z, marks):
    prev = mid = worst = 1.0
    dd1 = dd2 = all_down = 0.0
    incomplete = timed = high_day = low_day = hh = fall = 0

    lookup = {d: v for d, v in marks.groupby("day")}
    lag = z.cash.shift(fill_value=1.0)
    for i, row in z.iterrows():
        if i not in lookup:
            np.testing.assert_allclose(prev, row.nav, atol=1.0e-10)
            continue
        h = lookup[i]
        records = list(h.itertuples())
        paths = [a.raw.get(str(x.symbol) + "_" + str(i)) for x in records]
        missing = any(v is None for v in paths)
        timed += 1
        incomplete += int(missing)
        clock = (
            np.array([1500])
            if missing
            else np.unique(np.concatenate([v[:, 0] for v in paths]))
        )
        total = np.full((len(clock), 3), lag.loc[i])
        floor = lag.loc[i]
        for x, v in zip(records, paths, strict=True):
            bar = a.tape.bars[np.searchsorted(a.tape.day, i), x.c]
            if missing:
                v = np.array([[1500, *bar[1:5]]])
                if not bar[1]:
                    total += x.end_value
                    floor += x.end_value
                    continue
            rate = x.units * bar[7] * 0.01
            # 压力情形将昨收持仓按当日下限计价，假设集中跌停无法卖。新买只保留现金。
            if not x.buy:
                floor += bar[6] * rate if bar[6] > 0 and rate > 0 else x.start_value
            val = v[:, 2:5].astype(float) * rate
            if x.buy or x.sell:
                k = (
                    0
                    if x.opening
                    else int(
                        np.flatnonzero(
                            (v[:, 3] < x.quote) if x.buy else (v[:, 2] > x.quote)
                        )[0]
                    )
                )
                amount = x.px * rate
                if x.buy:
                    val[:k] = amount
                    val[k, 0] = max(amount, val[k, 0])
                    val[k, 1] = min(amount, val[k, 1])
                    val -= amount
                else:
                    val[k:] = amount
                    if not x.opening:
                        val[k, 0] = max(amount, v[k, 2] * rate)
                        val[k, 1] = min(amount, v[k, 3] * rate)
            # 个别时刻无量时只向前持有已见收盘，不能回填下一笔报价。
            index = np.searchsorted(v[:, 0], clock, side="right") - 1
            block = val[np.maximum(index, 0)]
            absent = (index >= 0) & (v[np.maximum(index, 0), 0] != clock)
            block[absent] = block[absent, 2, None]
            block[index < 0] = x.start_value
            total += block
        assert abs(total[-1, 2] - row.nav) < 1.0e-8, (i, total[-1], row.nav)
        p1 = np.maximum.accumulate(np.maximum(mid, total[:, 2]))
        p2 = np.maximum.accumulate(np.maximum(worst, total[:, 0]))
        draw1 = 1 - total[:, 2] / p1
        draw2 = 1 - total[:, 1] / p2
        if draw1.max() > dd1:
            dd1 = draw1.max()
            high_day = i
        if draw2.max() > dd2:
            dd2 = draw2.max()
            low_day = i
            hh = int(clock[draw2.argmax()])
        if 1 - floor / prev > all_down:
            all_down = 1 - floor / prev
            fall = i
        mid = p1[-1]
        worst = p2[-1]
        prev = row.nav
    return dict(
        days=timed,
        no_minute=incomplete,
        close_dd=z.dd.max(),
        minute_dd=dd1,
        minute_day=high_day,
        worst_dd=dd2,
        worst_day=low_day,
        hhmm=hh,
        floor_loss=all_down,
        floor_day=fall,
    )


def evidence(a, q):
    tables = defaultdict(list)
    checks = []
    bound = []
    book = []
    summary = []
    for k, r in q.items():
        # 交易证据为从原股复权与现金独立计算，日表对照全部列。
        for s, m in [
            (G, "matched"),
            (MAIN if not isinstance(r, dict) else G, "five"),
            (G, "direct"),
        ]:
            z, d, error = verify(a, r, s, m)
            checks.append(dict(tag=k, start=s, mode=m, days=len(z), max_error=error))
            if s != G or m != "matched":
                continue
            tickets = d["tickets"]
            for side, group in tickets.groupby("side"):
                x = group[group.px > 0]
                focus = x[~x.opening]
                summary.append(
                    dict(
                        tag=k,
                        side=side,
                        requests=len(group),
                        filled=len(x),
                        direct=x.direct.sum(),
                        proxy=(x.opening & ~x.direct).sum(),
                        deep=(focus.depth >= 5).sum(),
                        thin=focus.depth.between(0, 4).sum(),
                        unknown=(focus.depth < 0).sum(),
                        total_missing=(x.depth < 0).sum(),
                    )
                )
            for name, frame in d.items():
                if len(frame):
                    tables[name].append(frame.assign(tag=k))
            bound.append(dict(tag=k, **intraday(a, z, d["marks"])))
            for role in ("primary", "extra", "both"):
                val = d["trades"]
                if role != "both":
                    val = val[val["add"] == (role == "extra")]
                marks = d["marks"]
                if role != "both":
                    marks = marks[marks["add"] == (role == "extra")]
                live = 0.0
                if len(d["unclosed"]):
                    live = sum(
                        u.log
                        for u in d["unclosed"].itertuples()
                        if role == "both" or u.add == (role == "extra")
                    )
                weights = val["log"].clip(lower=0).sort_values(ascending=False)
                full = val["log"].sum() + live
                book.append(
                    dict(
                        tag=k,
                        role=role,
                        n=len(val),
                        wins=(val.stock > 1.0e-11).sum(),
                        win=(val.stock > 1.0e-11).mean(),
                        portion=val.portion.mean(),
                        profit=marks.pnl.sum(),
                        log=full,
                        realized=val["log"].sum(),
                        open_log=live,
                        log_share=full / np.log(z.nav.iloc[-1]),
                        best=weights.iloc[:1].sum(),
                        top3=weights.iloc[:3].sum(),
                        effective=(weights.sum() ** 2 / (weights**2).sum())
                        if weights.sum() > 0
                        else np.nan,
                    )
                )
    out = {k: pd.concat(v, ignore_index=True) for k, v in tables.items()}
    trades = out["trades"]
    pri = pd.read_csv(PRIOR / "trades.csv").replace({"tag": {"half_steady": "S"}})
    pri = pri[pri.tag.isin(OLD) & (pri.start == G)]
    ref = pri.set_index(["tag", "signal"]).sort_index()
    comp = trades[trades.tag.isin(OLD)].set_index(["tag", "signal"]).sort_index()
    assert ref.index.equals(comp.index)
    np.testing.assert_array_equal(ref.code, comp.symbol)
    for col in [
        "buy",
        "sell",
        "stock",
        "reserved",
        "account",
        "leg",
        "bid",
        "paid",
        "ask",
        "exit_price",
    ]:
        np.testing.assert_allclose(comp[col], ref[col], rtol=1.0e-9, atol=1.0e-10)
    out.update(
        checking=pd.DataFrame(checks),
        bounds=pd.DataFrame(bound),
        roles=pd.DataFrame(book),
        proof=pd.DataFrame(summary),
    )
    return out
