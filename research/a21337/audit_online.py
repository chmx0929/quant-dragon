"""核对历史 tuned2026 的排名和成交。现行限价版用 validation.settled 逐日复算。"""

import numpy as np
import pandas as pd
from research.a21337.tuned2026 import spec as cfg
from research.a21337.tuned2026 import book, model
from .common import OUT, load


def audit():
    keys = (
        "features",
        "eligible",
        "graph_days",
        "graph_codes",
        "picks",
        "gates",
        "opening",
        "raw_open",
        "raw_ref",
        "gap",
        "sale",
        "mark",
    )
    data = {key: load("recent", key) for key in keys}
    days, codes = data["graph_days"], data["graph_codes"]
    m = pd.read_csv(OUT / "recent/market.csv", dtype={"day": str})
    nav = pd.read_csv(OUT / "nav.csv", dtype={"day": str}).query("model=='tuned2026'")
    expected = pd.read_csv(
        OUT / "tuned2026_ledger.csv", dtype=str, keep_default_na=False
    )
    assert days.tolist() == nav.day.tolist() == m.day.tolist()
    assert np.all(codes[1:] > codes[:-1])
    held = None
    last = None
    cash = 1.0
    records = []
    values = []
    hits = wins = closed = cancel = 0
    for t, row in enumerate(m.to_dict("records")):
        day = row["day"]
        if last:
            tick = None
            code = held["code"] if held else last["code"]
            if code:
                j = int(codes.searchsorted(code))
                tick = {
                    field: float(data[key][t, j])
                    for field, key in [
                        ("price", "raw_open"),
                        ("ref", "raw_ref"),
                        ("opening", "opening"),
                        ("mark", "mark"),
                    ]
                }
                tick.update(
                    buy=bool(np.isfinite(data["gap"][t, j])),
                    sell=bool(data["sale"][t, j]),
                    close=None,
                )
            held, event = book.settle(day, last, tick, True)
            if event["kind"] == "模型卖出":
                cash *= 1 + event["gain"]
                closed += 1
                wins += int(event["gain"] > 0)
                records[-1] += [event["signal"], day]
            elif event["kind"] == "取消":
                cancel += 1
                records[-1] += ["开盘触线", "", ""]
            elif event["kind"] == "模型买入":
                hits += 1
                records[-1] += ["成交"]
        values.append(cash * (1 + held["return"] if held else 1))
        assert np.isclose(values[-1], nav.nav.iloc[t], rtol=1e-10, atol=1e-10), (
            day,
            values[-1],
            nav.nav.iloc[t],
        )
        row.update(sentiment=row["score"], limit_up=row["count"])
        leg, gate = model.branch(row)
        assert gate == data["gates"][leg.market, t], day
        for spec in cfg.BRANCHES.values():
            pick, _, _ = model.rank(data["features"][t], data["eligible"][t], spec)
            assert pick == data["picks"][spec.buy, t], (
                day,
                spec.buy,
                pick,
                data["picks"][spec.buy, t],
            )
            _, control = model.branch(
                dict(row, above20=1.0 if spec == cfg.LEADER else 0.0)
            )
            assert control == data["gates"][spec.market, t], (day, spec.market)
            if leg == spec:
                best = pick
        buy = held is None and gate and best >= 0
        last = dict(
            date=day,
            next_day=days[t + 1] if t + 1 < len(days) else "",
            has_buy=buy,
            side=leg.buy,
            position=held,
            code=codes[best] if buy else "",
            name="",
            has_sell=bool(held and held["exit_reason"]),
        )
        if buy:
            records.append([day, last["code"], last["next_day"]])
    ref = expected[
        ["信号日", "股票代码", "计划日", "状态", "退出信号", "平仓日"]
    ].apply(lambda col: col.str.replace(r"\.0$", "", regex=True))
    assert records == ref.values.tolist()
    dd = 1 - values / np.maximum.accumulate(values)
    return dict(
        days=len(days),
        rankings=len(days) * 2,
        signals=len(records),
        canceled=cancel,
        entries=hits,
        wins=wins,
        closed=closed,
        return_pct=100 * (values[-1] - 1),
        drawdown_pct=100 * float(max(dd)),
    )


if __name__ == "__main__":
    print(audit())
