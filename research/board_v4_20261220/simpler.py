"""主结果封存后的反证。S 保留 R25，始终半幅调仓，五日高板减半，不改 v4 买价。"""

from __future__ import annotations

from itertools import product


def test(a, q, e, z, early=False):
    import numpy as np
    import pandas as pd

    from research.auction_v4_20261219.balance import weighted
    from research.auction_v4_20261219.combine import heat_flags
    from research.auction_v4_20261219.config import DIRECT
    from research.auction_v4_20261219.exposure import scale, stock
    from research.auction_v4_20261219.risk import diagnostics, equalize
    from research.auction_v4_20261219.single import R25

    from .accounts import MAIN, H, V, X, brief, daily
    from .prices import high, top_by
    from .smooth import HALF, THRESHOLDS, WINDOWS, reduce, second

    base = "steady"
    chosen = "half_steady"
    sources = []
    near = []
    budgets = []
    risk = []
    hot = heat_flags(a)[1]
    periods = (20110101,) if early else (20170101, MAIN, 20220101, 20230410, DIRECT)
    # 原买价决定买入机会，预算与是否启用半幅不会改变成交股票或卖出时钟。
    for start, mode in product(periods, ("matched", "open", "direct", "late")):
        ref = daily(q[H], start, mode)
        item = daily(q[chosen], start, mode)
        cols = [
            "order",
            "bought",
            "px1",
            "ask",
            "sold",
            "sold_fen",
            "gain",
            "sid",
            "deferred",
        ]
        np.testing.assert_array_equal(ref[cols], item[cols])
        if start == DIRECT:
            np.testing.assert_allclose(item, ref, atol=1e-11)
        for tag in (chosen, HALF, H, base, X):
            original, (b, rule, k) = q[tag]
            result = daily(q[tag], start, mode)
            wants = diagnostics(daily(q[V], start, mode))
            fit = equalize(original, result, k, rule, start, mode, wants, "vol")
            if fit is None:
                continue
            risk.append(
                dict(
                    tag=tag,
                    start=start,
                    mode=mode,
                    rel_to_v4=(fit["gain"] + 1) / (1 + wants["gain"]) - 1,
                    **fit,
                )
            )
    if not early:
        second_max = second(e, z)
        names = {
            "all": z.all_hi.to_numpy(),
            "mature": z.old_hi.to_numpy(),
            "second": high(second_max).to_numpy(),
            "average": high((second_max + z.board) / 2).to_numpy(),
            "off": np.zeros_like(hot),
        }
        for label, codes in [("pair", ["003039.SZ", "603290.SH"]), ("IPO_only", [])]:
            if codes:
                names[label] = high(
                    top_by(e, z.index, mask=~e.ts_code.isin(codes))
                ).to_numpy()
            else:
                names[label] = z.distinct.to_numpy()
        tops = e[e.young & (e.day >= 20191201) & e.height.eq(e.day.map(z.board))]
        heights = tops.groupby("ts_code").height.max()
        for code in heights[heights >= 8].index:
            stamps = tops[tops.ts_code == code].day
            h = z.board.where(~z.index.isin(stamps), second_max)
            names[code] = high(h).to_numpy()
        for name, flag in names.items():
            case = reduce(a, q, base, flag * 20)
            for mode in ("matched", "direct"):
                sources.append(dict(source=name, mode=mode, **brief(case, MAIN, mode)))
    m = a.x.frame.board.astype(float).copy()
    m[a.days < 20110101] = np.nan
    for w, h in product(WINDOWS, THRESHOLDS):
        flag = high(m, w, h).to_numpy()
        item = reduce(a, q, base, flag * 20)
        for s, mode in product(periods, ("matched", "direct")):
            origin = brief(q[base], s, mode)
            v = brief(item, s, mode)
            near.append(
                dict(
                    span=w,
                    level=h,
                    start=s,
                    mode=mode,
                    vs_off=(v["gain"] + 1) / (origin["gain"] + 1) - 1,
                    dd_delta=v["dd"] - origin["dd"],
                    **v,
                )
            )
    for length in (10, 14, 20):
        vol = stock(a, length)[0].atr.to_numpy()
        for target, slope, reserve in product(
            (3.0, 4.0, 5.0), (0.25, 0.5, 0.75), (0.95, 1.0)
        ):
            raw = np.clip(np.where(np.isfinite(vol), vol / target, 1.0), 0.5, 1.5)
            unit = scale(np.minimum(1.25, 1 + slope * (raw - 1)) * reserve)
            unit = scale(unit * np.where(hot, 0.5, 1.0))
            case = (a, (weighted(a, unit), R25, unit))
            if (length, target, slope, reserve) == (14, 4.0, 0.5, 1.0):
                np.testing.assert_allclose(unit, q[chosen][1][2], atol=1e-12)
            for s, mode in product(periods, ("matched", "direct", "late")):
                budgets.append(
                    dict(
                        length=length,
                        target=target,
                        slope=slope,
                        reserve=reserve,
                        start=s,
                        mode=mode,
                        **brief(case, s, mode),
                    )
                )
    return [pd.DataFrame(r) for r in (sources, near, budgets, risk)]


def build():
    import pandas as pd

    from .accounts import init
    from .prices import data
    from .smooth import add
    from .tests_market import options

    e, z = data()
    a, q = init()
    # 此处只复用定义好的预算，不使用此前的价格推断扩展或离线启动档案。
    from research.auction_v4_20261219.single import strategies

    q["steady"] = (a, strategies(a, 20200101)["steady"])
    v = test(a, add(a, q), e, z)
    b, r = init(True)
    u = test(b, add(b, options(b, r, True)), None, None, True)
    return {
        k: pd.concat([new, old], ignore_index=True)
        for k, new, old in zip(
            ["sensitivity", "windows", "budgets", "equal_risk"], v, u, strict=True
        )
    }


if __name__ == "__main__":
    from .isolated import run

    run("simpler", "simple", build)
