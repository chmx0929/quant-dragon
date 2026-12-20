"""每月独立空仓起步，检查窗口端点、触发阈值和一档未成的影响。"""

from itertools import product
import numpy as np
import pandas as pd
from .config import STARTS, DIRECT, marked, write
from .guarded import History, BASE, RULE, march, EMPTY, TESTS
from .study import cooling
from .overnight import observations
from research.regime_v4_20261219.inputs import Quotes


def prefix(a, early):
    days = a.days
    quotes = a.x.bars
    lo = int(days.searchsorted(20110101))
    rows = []
    for mode in (0, 2, 5):
        r = np.array(RULE)
        whole = march(days, quotes, a.p, a.cool, a.calm, lo, len(days), r, mode, EMPTY)
        for k in range(lo + 1, len(days) + 1):
            history = Quotes(quotes.values[:k], quotes.index, days[:k])
            result = march(
                days[:k],
                history,
                a.p[:k],
                a.cool[:k],
                a.calm[:k],
                lo,
                k,
                r,
                mode,
                EMPTY,
            )
            np.testing.assert_array_equal(result, whole[: k - lo])
        length = len(whole)
        rows.append(
            dict(early=early, mode=mode, days=length, rows=length * (length + 1) // 2)
        )
    return rows


def pair(a, b):
    x, y = marked(a), marked(b)
    return dict(
        w=y["w"],
        n=y["n"],
        gain=y["gain"],
        dd=y["dd"],
        v4w=x["w"],
        v4n=x["n"],
        v4gain=x["gain"],
        v4dd=x["dd"],
        relative=(1 + y["gain"]) / (1 + x["gain"]) - 1,
        win_delta=y["win"] - x["win"],
        dd_delta=y["dd"] - x["dd"],
        score_delta=y["score"] - x["score"],
        delays=y["deferred"],
    )


def rolling(a, early):
    dates = pd.to_datetime(a.days.astype(str))
    first = pd.Timestamp(2011 if early else 2017, 1, 1)
    last = pd.Timestamp(2017, 1, 1) if early else pd.Timestamp(2026, 12, 1)
    tests = []
    for month in pd.date_range(first, last, freq="MS"):
        start = int(month.strftime("%Y%m%d"))
        for step in (12, 24, 36):
            end = month + pd.DateOffset(months=step)
            if end > last:
                continue
            stop = int(end.strftime("%Y%m%d"))
            for mode in ("matched", "open", "miss"):
                v = a.frame(start, BASE, mode, stop)
                for tag in ("mature", "all_bid", "gain", "half"):
                    if tag != "mature" and mode != "matched":
                        continue
                    f = a.frame(start, TESTS[tag], mode, stop)
                    tests.append(
                        dict(
                            start=start,
                            end=int(f.index[-1]),
                            duration=step,
                            tag=tag,
                            mode=mode,
                            **pair(v, f),
                        )
                    )
    assert dates.is_monotonic_increasing
    return tests


def window_table(f):
    rows = []
    for key, lo, stop in (
        ("early", 20110101, 20170101),
        ("all", 20170101, 20270101),
        ("main", 20200101, 20270101),
        ("recent", 20240101, 20270101),
        ("direct", DIRECT, 20270101),
    ):
        for (tag, mode, n), df in f[f.start.between(lo, stop - 1)].groupby(
            ["tag", "mode", "duration"]
        ):
            pos = df.relative > 1e-9
            neg = df.relative < -1e-9
            ok = (df.dd_delta <= 1e-9) & (df.win_delta >= -1e-9)
            rows.append(
                dict(
                    stage=key,
                    tag=tag,
                    mode=mode,
                    months=n,
                    periods=len(df),
                    up=pos.sum(),
                    loss=neg.sum(),
                    both=int((pos & ok).sum()),
                    higher_score=(df.score_delta > 1e-9).sum(),
                    worst=df.relative.min(),
                    median=df.relative.median(),
                    best=df.relative.max(),
                    start_min=int(df.loc[df.relative.idxmin(), "start"]),
                    higher_dd=int((df.dd_delta > 1e-9).sum()),
                )
            )
    return write("windows", rows)


def stress(a, early):
    """每次只增加一个实际成交环节的执行故障。冲击后的报价、选股、资金全部重新计算。"""
    failures, aggregate = [], []
    for s in STARTS[-1:] if early else STARTS[:-1]:
        v = a.frame(s, BASE)
        f = a.frame(s)
        shocks = np.zeros((len(a.days), 3))
        lo = a.days.searchsorted(s)
        ix = np.arange(lo, len(a.days))
        for test, slot, mask in [
            ("omit_all_buy", 0, f.bought > 0),
            ("omit_second", 1, f.px2 > 0),
            ("delay_all_sell", 2, f.sold > 0),
            ("delay_repriced", 2, (f.sold > 0) & (f.active > 0)),
        ]:
            for t in ix[mask]:
                d = a.days[t]
                shocks[t, slot] = 1
                g = a.frame(s, shock=shocks)
                alt = (
                    a.frame(s, BASE, shock=shocks)
                    if test in ("omit_all_buy", "delay_all_sell")
                    else v
                )
                sid = abs(int(f.loc[d, "sid"]))
                rows = pair(alt, g)
                failures.append(
                    dict(start=s, day=d, code=a.x.stocks[sid], test=test, **rows)
                )
                shocks[t, slot] = 0
            assert not shocks.any()
        for label, slot in (("omit_second", 1), ("delay_repriced", 2)):
            piv = pd.DataFrame(
                [r for r in failures if r["start"] == s and r["test"] == label]
            )
            if not len(piv):
                continue
            aggregate.append(
                dict(
                    start=s,
                    test=label,
                    n=len(piv),
                    reverse=int((piv.relative < -1e-9).sum()),
                    worst=piv.relative.min(),
                    worst_date=piv.loc[piv.relative.idxmin(), "day"],
                    median=piv.relative.median(),
                    best=piv.relative.max(),
                    max_dd=piv.dd.max(),
                    base_relative=f.nav.iloc[-1] / v.nav.iloc[-1] - 1,
                )
            )
    return failures, aggregate


def vicinity(a, early):
    """给定中心规则，不在表内再择优。同一批观察中每次锁定一个相邻区域。"""
    days = a.days
    frame = a.x.frame
    tail = observations(a.x)
    settings = []

    def add(family, params, rule, cam=None, cold=None):
        settings.append(
            (
                family,
                params,
                rule,
                a.calm if cam is None else cam,
                a.cool if cold is None else cold,
            )
        )

    for w, bid, sell, wait in product(
        (0.25, 0.5, 0.75), (40, 50, 60), (15, 20, 25, 30, 35), (1, 2)
    ):
        add("price", f"{w}_{bid}_{sell}_{wait}", (w, bid, sell, wait, 1))
    for heat, cnt, base_window in product((90, 95, 100), (15, 20, 25), (50, 60, 70)):
        add(
            "cold",
            f"{heat}_{cnt}_{base_window}",
            RULE,
            cold=cooling(frame["count"], cnt, base_window, heat),
        )
    for pct, number, share in product((4, 5, 6), (2, 3, 4), (0.015, 0.02, 0.025)):
        add(
            "tail",
            f"{pct}_{number}_{share}",
            RULE,
            cam=(tail[f"tail{pct}"].rolling(number).mean() < share).to_numpy(),
        )
    rows = []
    old_calm, old_cool = a.calm, a.cool
    for s in STARTS[-1:] if early else STARTS[:-1]:
        for mode in ("matched", "open", "miss"):
            v = a.run(s, BASE, mode)
            for family, label, r, m, h in settings:
                a.calm, a.cool = m, h
                g = a.run(s, r, mode)
                win = g[:, 4].sum() / max(g[:, 3].sum(), 1)
                ref = v[:, 4].sum() / max(v[:, 3].sum(), 1)
                rows.append(
                    dict(
                        start=s,
                        mode=mode,
                        group=family,
                        policy=label,
                        relative=g[-1, 0] / v[-1, 0] - 1,
                        dd_delta=g[:, 2].max() - v[:, 2].max(),
                        win_delta=win - ref,
                        n=g[:, 3].sum(),
                        w=g[:, 4].sum(),
                    )
                )
                a.calm, a.cool = old_calm, old_cool
    assert days[-1] == a.days[-1]
    return rows


def main():
    runs, check, miss, counts, neighbors = [], [], [], [], []
    for early in (False, True):
        a = History(early)
        check += prefix(a, early)
        runs += rolling(a, early)
        cases, agg = stress(a, early)
        miss += cases
        counts += agg
        neighbors += vicinity(a, early)
    write("guard_prefix", check)
    q = write("guard_failure", miss)
    write("failure_summary", counts)
    write("vicinity", neighbors)
    z = window_table(write("window_runs", runs))
    print("截断", sum(u["days"] for u in check), "故障路径", len(q))
    print(
        z[(z.tag == "mature") & (z["mode"] == "matched")]
        .round(5)
        .to_string(index=False)
    )


if __name__ == "__main__":
    main()
