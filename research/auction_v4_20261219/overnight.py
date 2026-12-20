"""风险信号只用截止 T 开盘已发生的缺口，绝不读取 T+1 判断是否报单。"""

from __future__ import annotations
import numpy as np
import pandas as pd

from research.regime_v4_20261219.panel import restore, model, cfg
from .config import (
    HERE,
    filehash,
    read,
    write,
    table,
    states,
    STARTS,
    base,
    ZERO,
    marked,
)
from .account import simulate
from .study import OFFER, set_bid

GAP_PIN = "10390f6b8761fa03d59e93981079616405cc15ba3c3464f37bacf73dbc43063b"
GROUPS = ("strong", "broad", "shape", "leaders", "breaks", "limit")
PRIMARY = "strong_q10"
MEASURES = ("q10", "q05", "red2", "shortfall", "median")
K = 14


def collect(early):
    assert filehash(HERE / "GAP_PLAN.md") == GAP_PIN
    p = restore(early)
    records = []
    hist = np.zeros(len(p.codes), np.int32)
    a = p.arrays
    for t, d in enumerate(p.days):
        f = p.f[t]
        ok = p.valid[t] & np.isfinite(f[:, 7])
        row = {"day": d, "size": int(ok.sum())}
        for pct in (3, 4, 5, 6, 7):
            row[f"tail{pct}"] = (
                np.sum(ok & (f[:, 0] < -pct)) / row["size"] if row["size"] else np.nan
            )
        if t:
            old = p.f[t - 1]
            hist += p.valid[t - 1] & (a["open"][t - 1] > 0)
            yesterday = p.valid[t - 1] & (hist >= 60) & np.isfinite(old[:, 0])
            r = old[:, 0]
            strong = (r > 3.5) & (r < 9.8)
            shape = strong & (old[:, 5] > 1) & (old[:, 6] > 0.65)
            leaders = model._rank_parts(old, p.eligible[t - 1], cfg.LEADER)[-1][
                "technical"
            ] & (old[:, 12] >= 5)
            breaks = model._rank_parts(old, p.eligible[t - 1], cfg.BREAKOUT)[-1][
                "technical"
            ]
            limit = (r > 0) & (
                np.rint(old[:, 8].astype(float) * 100) == a["ceil"][t - 1]
            )
            groups = (strong, np.ones(len(r), bool), shape, leaders, breaks, limit)
            op, ref = a["open"][t], a["ref"][t]
            usable = (
                (op > 0)
                & (ref > 0)
                & (a["floor"][t] > 0)
                & (a["ceil"][t] < 9999900)
                & (op >= a["floor"][t])
                & (op <= a["ceil"][t])
            )
            # 不要求今天收盘仍然符合技术或买入条件。
            for group, subset in zip(GROUPS, groups):
                j = yesterday & subset & usable
                n = int(j.sum())
                row[group + "_size"] = n
                if n >= 20:
                    gap = 100 * (op[j].astype(float) / ref[j] - 1.0)
                    q05, q10, median = np.quantile(gap, [0.05, 0.1, 0.5])
                    stats = (
                        -q10,
                        -q05,
                        np.mean(gap < -2 + 1e-10),
                        np.mean(np.maximum(0, -gap)),
                        -median,
                    )
                    for name, v in zip(MEASURES, stats):
                        row[f"{group}_{name}"] = v
        records.append(row)
    result = pd.DataFrame(records)
    x = read(early)
    np.testing.assert_array_equal(result.day, x.days)
    np.testing.assert_allclose(x.frame.drop_share, result.tail5, equal_nan=True)
    return result


def observations(x):
    df = table("market_tail")
    f = df[df.day.between(x.days[0], x.days[-1])].reset_index(drop=True)
    np.testing.assert_array_equal(f.day, x.days)
    return f


def measure(raw, n=5, period=240, quantile=0.90):
    """窗口内缺一天就不做当次判断，比较基准为今天以前最近 period 个有效观测值。"""
    risk = raw.rolling(n, min_periods=n).mean()
    history = (
        risk.dropna().shift(1).rolling(period, min_periods=period).quantile(quantile)
    )
    return risk, history.reindex(raw.index)


def switch(raw, n=5, period=240, quantile=0.90):
    a, b = measure(raw, n, period, quantile)
    return (a > b).to_numpy()


def plans(p, m, flag, side, rate=0.5):
    new = p.copy()
    env = m.copy()
    if side in ("both", "buy"):
        new[flag, 5:7] *= rate
    if side in ("both", "exit"):
        env[flag, K] = 1.0
    return new, env


def compare():
    rows, nearby, evidence = [], [], []
    for early in (False, True):
        x = read(early)
        y = observations(x)
        m = states(x)
        p = set_bid(x, 50)
        starts = STARTS[-1:] if early else STARTS[:-1]
        a, b = measure(y[PRIMARY])
        risk = (a > b).to_numpy()
        print("预设开盘下尾", early, b.notna().sum(), risk.sum())
        for s in starts:
            for side in ("v4", "combination", "buy", "exit", "both"):
                for rate in (0.5, 0.75) if side in ("buy", "both") else (0.5,):
                    v, env = plans(p, m, risk, side, rate)
                    if side == "v4":
                        v = base(x)
                    for mode in ("matched", "open", "direct"):
                        f = simulate(
                            x, ZERO if side == "v4" else OFFER, s, mode=mode, p=v, m=env
                        )
                        h = risk[-len(f) :]
                        rows.append(
                            dict(
                                start=s,
                                side=side,
                                rate=rate,
                                mode=mode,
                                orders_at_risk=np.sum(h * f.order),
                                exits_at_risk=np.sum(h * (f.trigger > 0)),
                                **marked(f),
                            )
                        )
                        if (
                            s == 20200101
                            and side == "combination"
                            and mode == "matched"
                        ):
                            for day, r in f[
                                (f.order == 1) | (f.trigger != 0)
                            ].iterrows():
                                t = int(x.days.searchsorted(day))
                                evidence.append(
                                    dict(
                                        day=day,
                                        event="entry" if r.order else "exit",
                                        mean=a.iloc[t],
                                        prior=b.iloc[t],
                                        active=risk[t],
                                    )
                                )
        seen = set()

        def record(indicator, n, period, q):
            key = (indicator, n, period, q)
            if key in seen:
                return
            seen.add(key)
            flag = switch(y[indicator], n, period, q)
            for side in ("buy", "exit", "both"):
                v, env = plans(p, m, flag, side)
                for s in starts:
                    f = simulate(x, OFFER, s, p=v, m=env)
                    h = flag[-len(f) :]
                    nearby.append(
                        dict(
                            start=s,
                            indicator=indicator,
                            window=n,
                            period=period,
                            cut=q,
                            side=side,
                            flagged=int(h.sum()),
                            buys=int(np.sum(h * f.order)),
                            sells=int(np.sum(h * (f.trigger > 0))),
                            **marked(f),
                        )
                    )

        for n in (3, 5, 10):
            for period in (120, 240, 480):
                for q in (0.8, 0.85, 0.9, 0.95):
                    record(PRIMARY, n, period, q)
        for group in GROUPS:
            for stat in MEASURES:
                record(group + "_" + stat, 5, 240, 0.9)
    write("gap_neighbors", nearby)
    write("gap_evidence", evidence)
    z = write("gap", rows)
    print(
        z[(z.start == 20200101) & (z["mode"] == "matched")][
            ["side", "rate", "orders_at_risk", "exits_at_risk", "w", "n", "gain", "dd"]
        ]
    )


if __name__ == "__main__":
    write("market_tail", pd.concat([collect(True), collect(False)], ignore_index=True))
    compare()
