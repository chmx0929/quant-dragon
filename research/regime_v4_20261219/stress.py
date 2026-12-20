"""补充研究的基准、分年、不同假设与多起点结果。"""

from __future__ import annotations
import numpy as np
import pandas as pd
from .revisit import full_book
from .validation import COLD, window, edge, persist, ASSUME, prepare
from .engine import MODES, simulate, metrics, run
from .nested import all_plans

REAL = ("V4", "L50", "H12", "L50H", "L30H", "L50H3")
MAJOR = ("V4", "L50", "H12", "L50H", "L30H")


def by_mode(x, p, lo, mode, capital=0, omit=-1):
    k = x.days.searchsorted(lo)
    raw = run(
        x.days,
        x.bars,
        p,
        k,
        len(x.days),
        MODES.index(mode),
        float(capital),
        False,
        omit,
    )
    nav, dd, n, w, orders, buys, held, small = raw[:8]
    assert nav > 0 and 0 <= dd < 1 and 0 <= w <= n <= buys <= orders
    score = (
        np.log(nav) * 242 / (len(x.days) - k)
        + 0.65 * ((w + 5) / (n + 10) - 0.5)
        - 0.80 * dd
    )
    return dict(
        n=n,
        w=w,
        win=w / max(1, n),
        gain=nav - 1,
        dd=dd,
        score=score,
        orders=orders,
        buy=buys,
        held=held,
        small=small,
    )


def cancellation(x, plans, start, mode, period):
    outputs = []
    f = {k: simulate(x, plans[k], start, mode=mode) for k in ("V4", "L50H")}
    for code, frame in f.items():
        sel = frame.index[frame.bought > 0]
        for day in sel:
            v = frame.loc[day]
            j = x.days.searchsorted(day)
            outcomes = {k: by_mode(x, plans[k], start, mode, omit=j) for k in f}
            indiv = outcomes[code]
            opp = metrics(f["V4"])
            matched = outcomes["V4"]
            challenger = outcomes["L50H"]
            outputs.append(
                dict(
                    source=code,
                    period=period,
                    mode=mode,
                    day=int(day),
                    symbol=x.stocks[abs(int(v.id))],
                    common_gain=challenger["gain"] - matched["gain"],
                    common_score=challenger["score"] - matched["score"],
                    common_dd=challenger["dd"] - matched["dd"],
                    alone_gain=indiv["gain"] - opp["gain"],
                    alone_score=indiv["score"] - opp["score"],
                    alone_dd=indiv["dd"] - opp["dd"],
                    **indiv,
                )
            )
    return outputs


def main():
    baseline = []
    years = []
    scenario = []
    cold = []
    missing = []
    series = []
    for early in (False, True):
        b = full_book(early)
        x = b.x
        plans = all_plans(b, not early)
        compare = prepare(b)
        checks = {**compare, **plans}
        for start, period in COLD.items():
            if (start < 20170101) != early:
                continue
            for mode in ASSUME:
                for code, p in plans.items():
                    f = simulate(x, p, start, mode=mode)
                    tags = dict(code=code, origin=start, mode=mode)
                    baseline.append(dict(**tags, period=period, **window(f)))
                    for y in np.unique(f.index // 10000):
                        years.append(
                            dict(
                                **tags,
                                year=y,
                                **window(f, y * 10000 + 101, y * 10000 + 1231),
                            )
                        )
                    if period in ("full", "standard"):
                        for key, lo, hi in [
                            ("carry24", 20240101, 20261231),
                            ("carry25", 20250116, 20261231),
                            ("development", 20170101, 20231231),
                            ("pre24", 20200101, 20231231),
                        ]:
                            if key == "development" and period != "full":
                                continue
                            baseline.append(
                                dict(**tags, period=key, **window(f, lo, hi))
                            )
                    if period == "standard" and code in ("V4", "L50H"):
                        series.append(
                            f[["nav", "drawdown", "held", "sold", "bought"]].add_prefix(
                                f"{code}_{mode}_"
                            )
                        )
                if period in ("standard", "test", "direct", "full", "early"):
                    missing.extend(cancellation(x, plans, start, mode, period))
            for mode, capital in [(m, 0) for m in MODES] + [
                (m, c) for m in ASSUME for c in (100000, 500000, 1000000)
            ]:
                for code, p in checks.items():
                    if code not in MAJOR and period not in ("standard", "test"):
                        continue
                    scenario.append(
                        dict(
                            code=code,
                            period=period,
                            mode=mode,
                            capital=capital,
                            **by_mode(x, p, start, mode, capital),
                        )
                    )
            print("已测", period, len(plans), flush=True)
        # 每个自然月首个交易日重启。至少保留一个交易年的观察长度。
        monthly = x.days[np.flatnonzero(np.r_[True, np.diff(x.days // 100) != 0])]
        for start in monthly[monthly <= x.days[-242]]:
            for code, p in plans.items():
                for mode in ASSUME:
                    cold.append(
                        dict(
                            code=code,
                            from_day=start,
                            mode=mode,
                            early=early,
                            **by_mode(x, p, start, mode),
                        )
                    )
    persist(
        "followup_summary", edge(pd.DataFrame(baseline), ["origin", "mode", "period"])
    )
    persist("followup_yearly", edge(pd.DataFrame(years), ["origin", "mode", "year"]))
    persist("scenario", edge(pd.DataFrame(scenario), ["period", "mode", "capital"]))
    persist("monthly", edge(pd.DataFrame(cold), ["from_day", "mode"]))
    persist("omitted", missing)
    persist("path", pd.concat(series, axis=1).reset_index())


if __name__ == "__main__":
    main()
