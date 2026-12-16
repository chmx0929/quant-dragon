"""按连续账户计算净值、分期、胜率、去极值、成交暴露。"""

import numpy as np
import pandas as pd
from ..settings import COST, START, END, TRAIN, require


def period(history, trades, start=START, stop=END):
    day = history.day.astype(str)
    nav = history.nav.to_numpy(float)
    take = ((day >= start) & (day <= stop)).to_numpy()
    index = np.flatnonzero(take)
    if len(index) == 0:
        raise ValueError("指定区间为空")
    equity = nav[take]
    initial = 1.0 if index[0] == 0 else nav[index[0] - 1]
    # 退市无可核对回款时可能已在前一期全损，此后没有可再投资本金。
    # 本期相对变化记零，全期继续保持净值零、回撤 100%。
    if initial == 0:
        require(np.all(equity == 0), "归零后的账户不允许重新注资")
        wealth = np.ones_like(equity)
    else:
        wealth = equity / initial
    path = np.r_[1.0, wealth]
    dd = 1 - path / np.maximum.accumulate(path)
    ret = (
        np.divide(path[1:], path[:-1], out=np.ones_like(path[1:]), where=path[:-1] > 0)
        - 1
    )
    net = np.empty(0)
    n = 0
    if len(trades):
        d = trades.exit.astype(str)
        z = trades.loc[(d >= start) & (d <= stop) & trades.net.notna(), "net"]
        net = z.to_numpy(float)
        n = len(z)
    w = int((net > 0).sum())
    annual = net.copy()
    if len(net) and {"spent", "entry"}.issubset(trades.columns):
        # 年初仍持仓时，只从该区间净值中剔除本期对该笔交易的贡献。
        part = trades.loc[z.index]
        carried = part.entry.astype(str).lt(start).to_numpy()
        annual[carried] = (1 + net[carried]) * part.spent.to_numpy(float)[
            carried
        ] / initial - 1
    gains = np.sort(annual[annual > 0])
    final = wealth[-1]
    sharpe = (
        np.sqrt(242) * ret.mean() / max(1e-12, ret.std(ddof=1)) if len(ret) > 1 else 0.0
    )
    return dict(
        start=start,
        stop=stop,
        n=n,
        w=w,
        win=w / max(n, 1),
        equity=float(final),
        dd=float(dd.max()),
        drop3=float(final / np.prod(1 + gains[-3:]) - 1),
        drop10=float(final / np.prod(1 + gains[-10:]) - 1),
        double_est=float(final * ((1 - 2 * COST) / (1 - COST)) ** n - 1),
        sharpe=float(sharpe),
        mean=float(net.mean()) if n else 0.0,
        worst=float(net.min()) if n else 0.0,
        days=len(ret),
    )


def split(history, trades):
    out = period(history, trades)
    groups = [("train", START, TRAIN), ("late", "20250101", END)] + [
        (str(y), f"{y}0101", min(END, f"{y}1231")) for y in range(2022, 2027)
    ]
    for name, first, end in groups:
        part = period(history, trades, first, end)
        for key in ("n", "win", "equity", "dd", "drop3"):
            out[f"{name}_{key}"] = part[key]
    require(
        abs(out["equity"] - out["train_equity"] * out["late_equity"]) < 1e-8
        and abs(out["late_equity"] - out["2025_equity"] * out["2026_equity"]) < 1e-8,
        "分段接续失败",
    )
    return out


def compare(v, control):
    return dict(
        y25=v["2025_equity"] > control["2025_equity"],
        y26=v["2026_equity"] > control["2026_equity"],
        enough=v["late_n"] >= 30,
        draw=v["late_dd"] <= control["late_dd"] + 1e-12,
        drop=v["late_drop3"] > 0,
        better=v["late_equity"] > control["late_equity"],
    )


def joined(records):
    return pd.concat(records, ignore_index=True) if records else pd.DataFrame()
