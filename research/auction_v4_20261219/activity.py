"""探索大盘平稳与个股活跃同时出现时的风险预算。股票振幅方向为事后假设。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .config import STARTS, DIRECT, HERE, filehash, write
from .exposure import scale, normalized, replay, stats, use, stock
from .guarded import History, RULE, BASE, maturity
from .tranches import ledger
from .evaluate import intervals

PIN = "df59918f89f3abb3a671a199525f636091ef3f68acc4c697b1ce770129e8d926"
FOCUS = (
    "same",
    "active",
    "market",
    "combined",
    "tight",
    "cut",
    "small",
    "basket",
    "ewm",
    "wider",
)


def ratios(a, windows=(7, 10, 12, 14, 16, 18, 20, 25, 30)):
    assert filehash(HERE / "ACTIVITY_PLAN.md") == PIN
    m = a.x.frame
    data = {}
    for n in windows:
        f, at = stock(a, n)
        for col in f.columns:
            arr = f.loc[at, col]
            old = arr.shift(1).rolling(120, min_periods=40).median().reindex(m.index)
            data[col + str(n)] = normalized(old, f[col])
        r = m.sse_1.rolling(n).std()
        med = r.shift().rolling(240).median()
        data[f"index{n}"] = normalized(r, med)
    for n in (10, 20, 40):
        x = m.sse_1.ewm(span=n, min_periods=n, adjust=False).std()
        data[f"ewm{n}"] = normalized(x, x.shift().rolling(240).median())
    return data


def plans(a):
    z = ratios(a)
    k = z["atr14"]
    v = z["index20"]
    y = np.sqrt(v * k)
    blend = np.sqrt(
        np.median([z[f"atr{i}"] for i in (10, 14, 20)], axis=0)
        * np.median([z[f"index{i}"] for i in (10, 20, 30)], axis=0)
    )
    ew = np.sqrt(k * z["ewm20"])
    options = {
        "same": np.ones(len(k)),
        "active": k,
        "market": v,
        "combined": y,
        "tight": np.clip(y, 0.75, 1.25),
        "cut": np.minimum(1.0, y),
        "small": y * 0.9,
        "basket": blend,
        "ewm": ew,
        "wider": y * 1.2,
        "half_beta": np.sqrt(y),
        "activity_cut": np.minimum(k, 1.0),
        "activity_tight": np.clip(k, 0.75, 1.25),
        "std": np.sqrt(v * z["std14"]),
        "gap": np.sqrt(v * z["gap14"]),
        "down": np.sqrt(v * z["down14"]),
    }
    return {name: scale(r) for name, r in options.items()}, z


def matched(a, s, policy, w, mode="matched"):
    f = replay(a, s, policy, w, mode)
    b = a.frame(s, policy, mode)
    for col in ("held", "order", "bought", "sold", "win", "trigger", "sid", "deferred"):
        assert np.array_equal(f[col], b[col])
    np.testing.assert_allclose(b.gain, f.gain, atol=1e-10, rtol=1e-11)
    k = use(f).mean() / use(b).mean()
    g = replay(a, s, policy, np.full(len(w), min(2.0, k)), mode)
    return f, b, g, k


def evaluate():
    allrows, annual, tickets, series = [], [], [], []
    for early in (False, True):
        a = History(early)
        choices, ind = plans(a)
        series.append(
            pd.DataFrame(
                {
                    "day": a.days,
                    "active14": ind["atr14"],
                    "market20": ind["index20"],
                    **choices,
                }
            )[(a.p[:, 0] != 0) & (a.days >= 20110101)]
        )
        for path, r in (("v4", BASE), ("mature", RULE)):
            for s in STARTS[-1:] if early else STARTS[:-1]:
                for name, w in choices.items():
                    for mode in (
                        (
                            "matched",
                            "open",
                            "miss",
                            "direct",
                            "late",
                            "tick",
                            "strict_tick",
                            "minute",
                            "repair",
                        )
                        if name in ("combined", "same", "active")
                        else ("matched",)
                    ):
                        ext = mode in ("minute", "repair")
                        row = dict(path=path, start=s, mode=mode, policy=name)
                        official = (
                            name in FOCUS
                            and mode == "matched"
                            and s in (20200101, DIRECT, 20110101, 20170101)
                        ) or ext
                        if not ext:
                            f, b, g, k = matched(a, s, r, w, mode)
                            row.update(
                                constant=k * 0.5,
                                same_gain=g.nav.iloc[-1] - 1,
                                same_dd=g.drawdown.max(),
                                timing=f.nav.iloc[-1] / g.nav.iloc[-1] - 1,
                                vs_base=f.nav.iloc[-1] / b.nav.iloc[-1] - 1,
                            )
                            if (
                                mode == "matched"
                                and name in FOCUS
                                and s in (20200101, DIRECT)
                            ):
                                annual.extend(
                                    dict(path=path, policy=name, start=s, **v)
                                    for v in intervals(f)
                                )
                        if official:
                            use_minutes = not ext and s >= 20200101
                            weights = (0.0, 0.0) if path == "v4" else (0.5, 1.0)
                            live, tx, _, intra = ledger(
                                a.x,
                                a.p,
                                s,
                                weights,
                                mode,
                                minute=use_minutes,
                                allow=maturity,
                                scale=w,
                            )
                            if ext:
                                live["used"] = np.where(
                                    live.bought > 0, live.cash.shift() - live.cash, 0.0
                                )
                                f = live
                            else:
                                cols = [k for k in live if k != "verify"]
                                np.testing.assert_allclose(
                                    live[cols], f[cols], rtol=1e-9, atol=2e-10
                                )
                                row["error"] = np.max(
                                    np.abs(live[cols].to_numpy() - f[cols].to_numpy())
                                )
                            if use_minutes:
                                row.update(
                                    mark_dd=intra["mark_dd"],
                                    worst_dd=intra["worst_dd"],
                                    worst_date=intra["worst_day"],
                                )
                            if (
                                s in (20200101, DIRECT)
                                and not ext
                                and name in ("combined", "same", "active", "cut")
                            ):
                                for t in tx:
                                    tickets.append(
                                        dict(path=path, policy=name, start=s, **t)
                                    )
                        allrows.append(dict(**row, **stats(f)))
    write("activity_inputs", pd.concat(series, ignore_index=True))
    write("activity_trades", tickets)
    write("activity_year", annual)
    z = write("activity", allrows)
    sample = z[(z.path == "mature") & (z.start == 20200101) & (z["mode"] == "matched")]
    print(
        sample[["policy", "gain", "dd", "mean_weight", "timing", "same_dd", "worst_dd"]]
        .round(5)
        .to_string(index=False)
    )


if __name__ == "__main__":
    evaluate()
