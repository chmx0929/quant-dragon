"""同信号日的价格反事实。每个机会独立空仓起算，不累计，不作为组合业绩。"""

from __future__ import annotations
import numpy as np
from .engine import SID, CAP, LEDGER, run
from .policies import core
from .revisit import full_book
from .transfer import universe
from .mechanism import cold
from .validation import ASSUME, persist


def isolated(x, one, t, m):
    """同日独立发单，持仓期内始终单股。未买入视为闲置现金，未能闭合的交易单列。"""
    stop = min(t + 16, len(x.days))

    def replay(end):
        return run(x.days, x.bars, one, t, end, m, 0.0, True, -1, True)

    book = replay(stop)
    if book[5] and not book[2] and stop < len(x.days):
        book = replay(len(x.days))
    if book[5] == 0:
        return (False, False, 0.0, 0.0, 0)
    if book[2] == 0:
        return (True, False, np.nan, np.nan, 0)
    assert book[2] == book[5] == book[4] == 1
    tape = book[-1]
    sale = np.flatnonzero(tape[:, LEDGER.index("sold")])
    assert len(sale) == 1 and sale[0] >= 2 and tape[1, LEDGER.index("bought")] == 1
    return (
        True,
        True,
        book[0] - 1,
        tape[sale[0], LEDGER.index("gain")],
        int(x.days[t + sale[0]]),
    )


def sample():
    b = full_book()
    x = universe(b)
    cool = cold(b.m["count"])
    for rank in range(x.ids.shape[1]):
        plan = core(x, ai=rank, bi=rank)
        one = np.zeros_like(plan)
        for t in np.flatnonzero((plan[:, SID] != 0) & (x.days >= 20200101)):
            if t + 1 >= len(x.days):
                continue
            code = x.stocks[abs(int(plan[t, SID]))]
            for m, mode in enumerate(ASSUME):
                one[t] = plan[t]
                base = isolated(x, one, t, m)
                one[t, CAP] -= 50
                alt = isolated(x, one, t, m)
                one[t] = 0
                assert not alt[0] or base[0]
                valid = (not base[0] or base[1]) and (not alt[0] or alt[1])
                yield dict(
                    mode=mode,
                    rank=rank + 1,
                    signal=x.days[t],
                    symbol=code,
                    branch=2903 if plan[t, SID] > 0 else 1277,
                    cool=cool[t],
                    valid=valid,
                    base_buy=base[0],
                    alternative_buy=alt[0],
                    date0=base[4],
                    date1=alt[4],
                    original=base[2],
                    lower=alt[2],
                    gross0=base[3],
                    gross1=alt[3],
                    diff=alt[2] - base[2],
                    missed=base[0] and not alt[0],
                    missed_win=base[0] and not alt[0] and base[2] > 1e-11,
                )


def analyze(data):
    for label, flags in [("first", data["rank"] == 1), ("others", data["rank"] > 1)]:
        for (mode, regime), g in data[flags].groupby(["mode", "cool"]):
            periods = {
                "standard": g,
                "from22": g[g.signal >= 20220101],
                "test": g[g.signal >= 20240101],
                "direct": g[g.signal >= 20250116],
            }
            periods.update(
                {str(year): rows for year, rows in g.groupby(g.signal // 10000)}
            )
            for period, frame in periods.items():
                z = frame[frame.valid]
                by_day = z.groupby("signal").aggregate(
                    delta=("diff", "mean"), miss=("missed", "mean")
                )
                # 同日等权计算每个机会的虚拟资产变化，不能相乘。多数名次的信号日重合。
                yield dict(
                    mode=mode,
                    group=label,
                    period=period,
                    cooling=regime,
                    opportunities=len(frame),
                    days=len(by_day),
                    unavailable=len(frame) - len(z),
                    filled_v4=z.base_buy.sum(),
                    filled_lower=z.alternative_buy.sum(),
                    missed_winners=z.missed_win.sum(),
                    missed_rest=z.missed.sum() - z.missed_win.sum(),
                    mean_equal_day=by_day.delta.mean(),
                    mean_equal_stock=z["diff"].mean(),
                    avg_change_kept=z.loc[z.alternative_buy, "diff"].mean(),
                    avg_change_missed=z.loc[z.missed, "diff"].mean(),
                    better_days=by_day.delta.gt(1e-10).sum(),
                    worse_days=by_day.delta.lt(-1e-10).sum(),
                )


if __name__ == "__main__":
    cases = persist("opportunity_trades", sample())
    result = persist("opportunities", analyze(cases))
    print(
        result.query(
            "mode=='matched' and group=='others' and period in ['standard','test','direct']"
        ).to_string(index=False)
    )
    print("未能结清", int((~cases.valid).sum()))
