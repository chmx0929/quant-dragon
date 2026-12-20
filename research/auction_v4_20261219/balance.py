"""主板市场波动和个股真实振幅的分配实验。只在原首名成立的信号日确定预算。"""

from __future__ import annotations
from copy import copy
import numpy as np
import pandas as pd

from .config import HERE, filehash, STARTS, DIRECT, write
from .exposure import scale, normalized, replay, stats, use
from .guarded import History, BASE, RULE, maturity
from .tranches import ledger
from .local import variables
from .evaluate import intervals

PIN = "142cbae72f57fc5312b147e71a689a18aff5ff7d912a560cbcac3f651c9c8e77"
MAIN = 20200101
ROUTES = {"v4": BASE, "mature": RULE}
FOCUS = (
    "plain",
    "local",
    "active",
    "balance",
    "three",
    "equal",
    "buffer",
    "ceiling",
    "agreement",
)
MODES = (
    "matched",
    "open",
    "direct",
    "tick",
    "late",
    "miss",
    "locked",
    "strict_tick",
    "adverse",
    "repair",
    "minute",
)


def blend(z, v, alpha=2 / 3):
    """几何平均在两个反向比例之间折中。对计算精度只在最后一步作统一取整。"""
    return z**alpha * v ** (1 - alpha)


def clipped(x, level=4.0):
    return np.clip(np.where(np.isfinite(x), x / level, 1.0), 0.5, 1.5)


def lagged(a, n=14):
    out = np.full(len(a.days), np.nan)
    v = a.x.bars
    for t in np.flatnonzero(a.p[:, 0]):
        i, j = v.index[abs(int(a.p[t, 0]))]
        if i < n:
            continue
        r, o, h, low, c = v.values[i - n : i, j, :5].T
        if ((r > 0) & (o > 0) & (h >= low) & (low > 0) & (c > 0)).all():
            out[t] = np.mean(100 * (np.maximum(h, r) - np.minimum(low, r)) / r)
    return out


def plans(a):
    assert filehash(HERE / "BALANCE_PLAN.md") == PIN
    f = variables(a)
    z = clipped(f.atr14.to_numpy())
    v = normalized(f.vol, 1.0)
    y = blend(z, v)
    y3 = blend(z, v, 0.75)
    same = np.where((z - 1) * (v - 1) > 0.0, y, 1.0)
    results = {
        "plain": np.ones(len(z)),
        "active": z,
        "local": np.clip(z, 0.75, 1.25),
        "market": v,
        "balance": y,
        "three": y3,
        "equal": np.sqrt(z * v),
        "agreement": same,
        "ceiling": np.minimum(y, 1.25),
        "buffer": 0.95 * y,
        "buffer90": 0.9 * y,
        "no_extra": np.minimum(1.0, y),
        "compact": np.clip(y, 0.75, 1.25),
        "delay": blend(clipped(lagged(a)), normalized(f.vol.shift(1), 1.0)),
        "delay_market": blend(z, normalized(f.vol.shift(1), 1.0)),
        "delay_stock": blend(clipped(lagged(a)), v),
        "round": np.round(y * 10.0) / 10,
        "amplify": 1.05 * y,
        "defense": blend(z, np.minimum(v, 1.0)),
        "no_relief": blend(z, np.maximum(v, 1.0)),
        "trend": np.sqrt(y),
        "arithmetic": (2 * z + v) / 3.0,
        "sv": blend(z, normalized(f.avgvol, 1.0)),
        "diluted": np.clip(z, 0.75, 1.25) * np.sqrt(v),
        "cautious": np.minimum(z, v),
        "prefer_active": np.maximum(z, v),
        "sse": blend(z, normalized(a.x.frame.sse_1.rolling(20).std(), 1.0)),
    }
    ok = (a.p[:, 0] != 0) & (a.days >= 20110101)
    for q in results.values():
        assert np.isfinite(q).all()
    f["stock"] = z
    f["market"] = v
    f["signal"] = ok
    return {k: scale(q) for k, q in results.items()}, f


def weighted(a, k):
    b = copy(a)
    b.p = a.p.copy()
    b.p[:, 5:7] *= k[:, None]
    assert (b.p[:, 5] <= 1).all() and (b.p[:, 6] > 0).all()
    return b


def exhaustive(a, k, route, start, mode, confirm=False):
    """逐日交易机、逐单独立账户分别计算，首分钟代理使用逐单账户。"""
    proxy = mode in ("repair", "minute")
    extra = {}
    if not proxy:
        f = replay(a, start, ROUTES[route], k, mode)
    tx = []
    if proxy or confirm:
        intraday = confirm and start >= MAIN
        g, tx, _, state = ledger(
            a.x,
            a.p,
            start,
            (0.5, 1.0) if route == "mature" else (0.0, 0.0),
            mode,
            minute=intraday,
            scale=k,
            allow=maturity,
        )
        if proxy:
            g["used"] = np.where(g.bought > 0, g.cash.shift() - g.cash, 0.0)
            f = g
        else:
            cols = [c for c in g if c != "verify"]
            np.testing.assert_allclose(f[cols], g[cols], rtol=1e-9, atol=1e-10)
            extra["error"] = np.abs(f[cols].to_numpy() - g[cols].to_numpy()).max()
        if intraday:
            extra.update(
                minute_dd=state["mark_dd"],
                worst_dd=state["worst_dd"],
                worst_date=state["worst_day"],
            )
    return f, tx, extra


def evaluate():
    results, years, deals, signals = [], [], [], []
    for early in (False, True):
        a = History(early)
        plans_by_name, info = plans(a)
        inputs = info.loc[
            info.signal, ["day", "atr14", "vol", "stock", "market"]
        ].copy()
        inputs["code"] = a.x.stocks[abs(a.p[info.signal, 0]).astype(int)]
        for tag in FOCUS:
            inputs[tag] = plans_by_name[tag][info.signal]
        signals.append(inputs)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            for route, rule in ROUTES.items():
                b = a.frame(s, rule)
                for name, w in plans_by_name.items():
                    for mode in MODES if name in FOCUS else ("matched",):
                        details = mode == "matched" and name in FOCUS
                        rec = dict(start=s, path=route, allocation=name, mode=mode)
                        f, tr, extra = exhaustive(a, w, route, s, mode, details)
                        if mode == "matched":
                            cols = [
                                "held",
                                "order",
                                "bought",
                                "sold",
                                "win",
                                "trigger",
                                "sid",
                                "deferred",
                            ]
                            np.testing.assert_array_equal(b[cols], f[cols])
                            np.testing.assert_allclose(b.gain, f.gain, atol=1e-11)
                            # 事后等投入的对照，绝不能放到下单时使用。
                            mult = use(f).mean() / use(b).mean()
                            same = replay(a, s, rule, np.full(len(a.days), mult))
                            extra.update(
                                constant=mult * 0.5,
                                same_gain=same.nav.iloc[-1] - 1,
                                same_dd=same.drawdown.max(),
                                vs_same=f.nav.iloc[-1] / same.nav.iloc[-1] - 1,
                                branch_half=int(
                                    ((b.fraction > 0) & (b.fraction < 0.5)).sum()
                                ),
                            )
                        if details and s in (MAIN, 20110101, 20170101, DIRECT):
                            years.extend(dict(**rec, **row) for row in intervals(f))
                            deals.extend(dict(**rec, **r) for r in tr)
                        results.append(dict(**rec, **stats(f), **extra))
    write("balance_signals", pd.concat(signals, ignore_index=True))
    write("balance_trades", deals)
    write("balance_year", years)
    u = write("balance", results)
    print(
        u[(u.start == MAIN) & (u["mode"] == "matched") & u.allocation.isin(FOCUS)][
            [
                "path",
                "allocation",
                "gain",
                "dd",
                "worst_dd",
                "mean_weight",
                "vs_same",
                "worst_day",
            ]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    evaluate()
