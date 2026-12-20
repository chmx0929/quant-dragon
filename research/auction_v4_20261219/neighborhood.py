"""仅作参数脆弱性和预设双报价诊断，保存整片邻域，不能重挑最赚钱的点。"""

import numpy as np
from .config import STARTS, states, read, base, write, marked, ZERO
from .study import OFFER, cooling, set_bid
from .account import simulate
from .overnight import observations, K


def variants(x):
    fee = x.frame["count"]
    p = set_bid(x, 50)
    m = states(x)
    y = observations(x)
    for level in range(0, 101, 5):
        yield "bid_bp", level, set_bid(x, level), m, OFFER
    for level in range(85, 106):
        yield "cool_pct", level, set_bid(x, 50, cooling(fee, level=level)), m, OFFER
    for n in (10, 15, 18, 19, 20, 21, 22, 25, 30):
        yield "heat_days", n, set_bid(x, 50, cooling(fee, current=n)), m, OFFER
    for n in (40, 50, 55, 59, 60, 61, 65, 70, 80):
        yield "heat_history", n, set_bid(x, 50, cooling(fee, previous=n)), m, OFFER
    for bp in range(-50, 101, 5):
        yield "ask_bp", bp, p, m, (1, bp, 2, -33, 0)
    for wait in range(1, 6):
        yield "wait_days", wait, p, m, (1, 25, wait, -33, 0)
    for n in range(1, 11):
        env = m.copy()
        env[:, K] = x.frame.drop_share.rolling(n).mean() - 0.02
        yield "drop_days", n, p, env, OFFER
    for pct in [
        0.5,
        1,
        1.25,
        1.5,
        1.75,
        1.9,
        2,
        2.1,
        2.25,
        2.5,
        2.75,
        3,
        3.5,
        4,
        5,
        10,
    ]:
        env = m.copy()
        env[:, K] = x.frame.drop_share.rolling(3).mean() - pct * 0.01
        yield "market_pct", pct, p, env, OFFER
    for pct in range(3, 8):
        env = m.copy()
        env[:, K] = y[f"tail{pct}"].rolling(3).mean() - 0.02
        yield "stock_pct", pct, p, env, OFFER
    for name, a in (
        ("only_A", x.frame.above20 >= 0.5),
        ("only_B", x.frame.above20 < 0.5),
    ):
        yield name, 50, set_bid(x, 50, cooling(fee) & a.to_numpy()), m, OFFER
    # 在低价股上，额外半个百分点可能只多一到两个最小变动单位。
    for minimum in (3, 4, 5, 6, 8, 10, 12, 15):
        px = x.features[np.abs(p[:, 0]).astype(int), 8]
        yield (
            "min_price",
            minimum,
            set_bid(x, 50, cooling(fee) & (px >= minimum)),
            m,
            OFFER,
        )
    for tag, r in (
        ("fixed_v4", ZERO),
        ("cost5", (2, 500, 1, 5, 0)),
        ("protect5", (1, -200, 1, 5, 0)),
    ):
        yield tag, 0, base(x), m, r
        yield tag, 50, p, m, r


def split(p, condition, bp, share):
    """同一只股票两张盘前买单。预算按限价分配，两单未用的资金不再下注。"""
    other = np.zeros((len(p), 4))
    other[1:, 2] = np.asarray(condition, dtype=float)[:-1] * share
    other[1:, 3] = p[:-1, 1] - bp
    return other


def check_split(x, f, c):
    t = x.days.searchsorted(f.index)
    a = f[(f.fill2 > 0) & (f.fill1 == 0)]
    assert not len(a) or np.all(a.weight == 1)
    active = (f.bought > 0) & (f.weight > 0)
    if active.any():
        a = f[active]
        prior = f.nav.shift(1)[active]
        frac = f.fraction.shift(1)[active]
        n1 = (1 - a.weight) / a.limit
        n2 = np.where(a.fill2 > 0, a.weight / a.limit2, 0.0)
        used = prior * frac * (n1 * a.fill1 + n2 * a.fill2)
        np.testing.assert_allclose(a.cash_used, used)
        np.testing.assert_allclose(a.qty, prior * frac * (n1 + n2) / (0.01 * a.factor))
        np.testing.assert_array_equal(a.weight, c[t[active], 2])


def run():
    nearby = []
    ladders = []
    for early in (False, True):
        x = read(early)
        m = states(x)
        p = base(x)
        starts = STARTS[-1:] if early else STARTS[:-1]
        reference = {
            (s, k): marked(simulate(x, ZERO, s, mode=k, p=p, m=m))
            for s in starts
            for k in ("matched", "open", "miss")
        }
        for param, value, plan, env, r in variants(x):
            for s in starts:
                for mode in ("matched", "open"):
                    f = simulate(x, r, s, mode=mode, p=plan, m=env)
                    ref = reference[s, mode]
                    a = marked(f)
                    nearby.append(
                        dict(
                            param=param,
                            value=value,
                            start=s,
                            mode=mode,
                            w=a["w"],
                            n=a["n"],
                            gain=a["gain"],
                            dd=a["dd"],
                            score=a["score"] - ref["score"],
                            relative=(1 + a["gain"]) / (1 + ref["gain"]) - 1,
                            dw=a["win"] - ref["win"],
                            dd_diff=a["dd"] - ref["dd"],
                        )
                    )
        for name, condition in (
            ("always", np.ones(len(p), bool)),
            ("cooling", cooling(x.frame["count"])),
        ):
            for bp in (25, 50, 75, 100):
                for weight in (0.25, 0.5, 0.75, 1.0):
                    c = split(p, condition, bp, weight)
                    for want in (False, True):
                        for s in starts:
                            for mode in ("matched", "open", "miss"):
                                f = simulate(
                                    x,
                                    OFFER if want else ZERO,
                                    s,
                                    mode=mode,
                                    p=p,
                                    m=m,
                                    changes=c,
                                )
                                if mode == "matched" and s in (20200101, 20110101):
                                    check_split(x, f, c)
                                a = marked(f)
                                ref = reference[s, mode]
                                if weight == 1.0:
                                    g = simulate(
                                        x,
                                        OFFER if want else ZERO,
                                        s,
                                        mode=mode,
                                        p=set_bid(x, bp, condition),
                                        m=m,
                                    )
                                    np.testing.assert_allclose(
                                        f.nav, g.nav, atol=1e-11, rtol=1e-11
                                    )
                                ladders.append(
                                    dict(
                                        start=s,
                                        mode=mode,
                                        side=name,
                                        bp=bp,
                                        share=weight,
                                        offer=want,
                                        w=a["w"],
                                        n=a["n"],
                                        gain=a["gain"],
                                        dd=a["dd"],
                                        relative=(1 + a["gain"]) / (1 + ref["gain"])
                                        - 1,
                                        score=a["score"] - ref["score"],
                                        splitfills=int(
                                            (
                                                (f.fill1 > 0)
                                                & (f.fill2 == 0)
                                                & (f.weight > 0)
                                            ).sum()
                                        ),
                                    )
                                )
    write("bid_ladder", ladders)
    z = write("neighborhood", nearby)
    print(
        z[(z["mode"] == "matched") & (z.start == 20200101)]
        .groupby("param")
        .relative.agg(["min", "median", "max"])
        .round(5)
    )


if __name__ == "__main__":
    run()
