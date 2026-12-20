"""替代规则事后探索。比较固定区间、执行压力、年龄控制和参数邻域。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from research.auction_v4_20261219.combine import heat_flags
from research.auction_v4_20261219.config import DIRECT
from research.auction_v4_20261219.exposure import stats
from research.auction_v4_20261219.fills import replay
from research.auction_v4_20261219.reoffer import policy
from research.auction_v4_20261219.risk import diagnostics, equalize
from research.auction_v4_20261219.single import checked, strategies

from .accounts import (
    MAIN,
    SOFT,
    H,
    L,
    V,
    X,
    Y,
    brief,
    daily,
    init,
    known_high,
    variant,
)
from .mechanism import veto
from .prices import high, top_by

STARTS = (20170101, MAIN, 20220101, 20230410, 20240101, DIRECT)
BOUNDS = (
    (20170101, 20200101),
    (MAIN, 20220101),
    (20220101, 20230410),
    (20230410, 20250101),
)
AGES = (0, 1, 5, 10, 15, 20, 25, 30, 40, 59, 60, 61, 90, 120)
BASIC = (
    V,
    H,
    L,
    X,
    Y,
    SOFT,
    "x_original",
    "h_original",
    "olderH_hybrid",
    "steady",
    "R25",
    "D20half",
)
OTHER = (
    "steady95",
    "reserve",
    "cap",
    "soft_cool",
    "participation",
    "height",
    "weak",
    "rank",
    "contradiction",
    "history",
)
ADV = (
    "steady",
    "reserve",
    "cap",
    "R25",
    "D20half",
    "h_original",
    "x_original",
    "weak",
    "soft_cool",
)


def conditions(m, n=240, q=0.9, span=5):
    """只读收盘数据。分位基准不含今日。资料不足时不开启额外风控。"""
    risk = m.premium.rolling(3).mean().lt(0)

    def large(x):
        avg = x.rolling(span).mean()
        prior = avg.shift().rolling(n).quantile(q)
        return avg.ge(prior) & avg.gt(0)

    multi = large(m.m_multi / m.m_count)
    mature = large(m.m_height)
    hot = large(m.board)
    return {
        name: v.to_numpy()
        for name, v in dict(
            participation=multi & risk,
            height=mature & risk,
            weak=risk,
            rank=hot,
            contradiction=hot & ~mature,
            history=hot & risk,
        ).items()
    }


def options(a, q, early=False, z=None):
    s = 20110101 if early else MAIN
    cold, hot = heat_flags(a)
    v = strategies(a, s)
    for k in ["steady", "steady95", "reserve", "R25", "D20half", "fresh", "strict"]:
        q[k] = (a, v[k])
    q["cap"] = (a, v["no_extra"])
    q["x_original"] = veto(q, hot, H)
    q["h_original"] = variant(a, q[H], factor=np.where(hot, 0.5, 1.0))
    q["soft_cool"] = variant(a, q[H], factor=np.where(cold, 0.9, 1.0))
    for label, flag in conditions(a.x.frame).items():
        q[label] = variant(a, q[H], factor=np.where(flag, 0.5, 1.0))
    if not early:
        mature = known_high(z, a)
        # 早期基于价格推断的扩展对照仅用于 2017–2019。主段五日窗口用逐股原件。
        check = veto(q, mature)
        for item in (q[Y], check):
            assert not np.any(item[0].p[mature & (a.days >= MAIN), 0])
        np.testing.assert_array_equal(
            q[Y][0].p[a.days >= MAIN], check[0].p[a.days >= MAIN]
        )
        q[Y] = check
        q["olderH_hybrid"] = variant(
            q[L][0], q[L], factor=np.where(mature, 0.5, 1.0), exact=True
        )
    return q


def inventory(a, q, early):
    rows = []
    periods = (
        [(20110101, None), (20110101, 20140101), (20140101, None)]
        if early
        else [*((i, None) for i in STARTS), *BOUNDS]
    )
    for label in (*BASIC, *OTHER, "fresh", "strict"):
        if label not in q:
            continue
        for s, end in periods:
            for mode in (
                "matched",
                "direct",
                "open",
                "miss",
                "late",
                "tick",
                "adverse",
            ):
                if (
                    end or (s in (20170101, 20220101, 20240101, 20230410))
                ) and mode not in ("matched", "direct"):
                    continue
                rec = brief(q[label], s, mode, end)
                rows.append(
                    dict(tag=label, start=s, end_exclusive=end or 0, mode=mode, **rec)
                )
    return rows


def age_effect(a, q, z, e):
    rows = []
    for threshold in AGES:
        maximum = top_by(e, z.index, mask=e.age >= threshold)
        hot = high(maximum)
        if threshold in (0, 60):
            key = X if not threshold else Y
            np.testing.assert_allclose(daily(veto(q, hot)), daily(q[key]), atol=1e-11)
        m = hot & (z.index >= MAIN)
        rows.append(
            dict(
                threshold=threshold,
                days=m.sum(),
                signals=(m & (a.p[:, 0] != 0)).sum(),
                **brief(veto(q, hot)),
            )
        )
    return rows


def source_controls(a, q, z, e):
    raws = {}
    raw_max = top_by(e, z.index)
    for name, series in dict(
        full=raw_max,
        chain=z.streak,
        old=z.older_top,
        old_chain=z.mature_streak,
        after_initial=z.opened,
        initial_only=z.initial,
        close_unlocked=z.board.astype(float).where(
            z.index > 20211231, z.price_unlocked
        ),
        price=z.board.astype(float).where(z.index > 20211231, z.from_price),
        mature_price=z.older_top.where(z.index > 20211231, z.price_old),
        main_mature=pd.Series(a.x.frame.m_height.to_numpy(), index=z.index),
    ).items():
        raws[name] = (high(series), raw_max)
    # 先独立识别前两只对删一反事实最敏感的股票。固定代码仅用于事后脆弱性诊断。
    leader_set = ("003039.SZ", "603290.SH")
    for codes in [leader_set, leader_set[:1], leader_set[1:]]:
        new = top_by(e, z.index, mask=~e.ts_code.isin(codes))
        raws["omit_" + "_".join(codes)] = (high(new), new)
    for label in ("only_IPO_difference", "none"):
        raws[label] = (
            z.distinct if label.startswith("only") else pd.Series(False, index=z.index),
            raw_max,
        )
    for lag in (1, 2, 3, 5):
        raws["lag_" + str(lag)] = (z.all_hi.shift(lag, fill_value=False), raw_max)
    rows = []
    for key, (flag, _) in raws.items():
        for response in ("skip", "half"):
            b = (
                veto(q, flag)
                if response == "skip"
                else variant(q[L][0], q[L], factor=np.where(flag, 0.5, 1.0), exact=True)
            )
            for mode in ("matched", "direct"):
                rows.append(
                    dict(
                        source=key,
                        response=response,
                        mode=mode,
                        days=flag.loc[MAIN:].sum(),
                        changes=flag.ne(z.all_hi).loc[MAIN:].sum(),
                        **brief(b, MAIN, mode),
                    )
                )
    return rows


def neighbors(a, q, early, z):
    height = a.x.frame.board.copy()
    height[a.days < 20110101] = np.nan
    series = {"all": height}
    if not early:
        series["old"] = z.older_top.fillna(z.price_old)
    windows = (
        [(20110101, None)]
        if early
        else [
            (20170101, 20200101),
            (MAIN, None),
            (MAIN, 20220101),
            (20220101, None),
            (20230410, None),
        ]
    )
    for kind, h in series.items():
        for span, level, target in product(
            [3, 5, 7, 10], range(10, 15), ["skip", "half"]
        ):
            mask = high(h, span, level).to_numpy()
            design = (
                veto(q, mask)
                if target == "skip"
                else variant(q[L][0], q[L], factor=np.where(mask, 0.5, 1.0), exact=True)
            )
            for start, stop in windows:
                at = (a.days >= start) & (a.days < (stop or 20270101))
                for mode in (
                    ("matched", "direct")
                    if start in (20110101, MAIN) and not stop
                    else ("matched",)
                ):
                    yield dict(
                        start=start,
                        end_exclusive=stop or 0,
                        mode=mode,
                        series=kind,
                        span=span,
                        level=level,
                        response=target,
                        days=(at & mask).sum(),
                        signals=(at & mask & (a.p[:, 0] != 0)).sum(),
                        **brief(design, start, mode, stop),
                    )


def quotes(a, q):
    """只检验 X 的局部报价及降温门偏差。所有路径都保留，包括未改变任何交易的参数。"""
    rows = []
    for lev in [90, 95, 100]:
        cold, hot = heat_flags(a, lev)
        for bid, prem in product([0, 25, 40, 45, 50, 55, 60, 75], [15, 25, 35]):
            b, r, _ = variant(a, q[H], discount=bid * cold, skip=hot)[1]
            rule = policy(prem, 2)
            for start, mode in [
                (MAIN, "matched"),
                (MAIN, "direct"),
                (20230410, "matched"),
                (DIRECT, "matched"),
            ]:
                f = b.run(start, rule, mode)
                n = f[:, 3].sum()
                w = f[:, 4].sum()
                rows.append(
                    dict(
                        lev=lev,
                        discount=bid,
                        ask=prem,
                        start=start,
                        mode=mode,
                        n=int(n),
                        w=int(w),
                        win=w / n,
                        gain=f[-1, 0] - 1,
                        dd=f[:, 2].max(),
                    )
                )
    return rows


def execution(a, q, tags):
    depth = []
    risk = []
    cache = {}
    trades = []
    for s in (MAIN, DIRECT):
        for tag in tags:
            old, (b, r, k) = q[tag]
            for mode in ("matched", "direct", "minute", "repair"):
                f, _, _ = checked(old, s, q[tag][1], mode, False)
                m = stats(f)
                risk.append(
                    dict(
                        tag=tag,
                        mode=mode,
                        start=s,
                        base="",
                        metric="raw",
                        **{
                            c: m[c]
                            for c in (
                                "w",
                                "n",
                                "win",
                                "gain",
                                "dd",
                                "volatility",
                                "mean_weight",
                            )
                        },
                    )
                )
                if mode == "matched" and tag != V:
                    for criterion in ("mean", "vol"):
                        other = diagnostics(daily(q[V], s))
                        u = equalize(old, f, k, r, s, mode, other, criterion)
                        if u is not None:
                            risk.append(
                                dict(
                                    tag=tag,
                                    mode=mode,
                                    start=s,
                                    base=V,
                                    metric=criterion,
                                    relative=(u["gain"] + 1) / (1 + other["gain"]) - 1,
                                    **u,
                                )
                            )
            for test in (
                "plain",
                "three",
                "five",
                "five_full",
                "short_price",
                "price",
                "fen",
                "only_buy",
                "only_sell",
                "missing",
                "eight",
            ):
                summary, rows = replay(b, s, r, test, cache, details=test == "plain")
                depth.append(
                    dict(
                        tag=tag,
                        start=s,
                        scene=test,
                        missed=sum(item["missed"] for item in rows),
                        **summary,
                    )
                )
                if s == MAIN and test == "plain":
                    trades.extend(dict(tag=tag, **row) for row in rows)
    return dict(
        depth=pd.DataFrame(depth),
        risk=pd.DataFrame(risk),
        executions=pd.DataFrame(trades),
    )


def evaluation(a, q, z, e):
    earlier, archive = init(True)
    options(earlier, archive, True)
    inv = inventory(a, q, False) + inventory(earlier, archive, True)
    grid = list(neighbors(a, q, False, z)) + list(neighbors(earlier, archive, True, z))
    return dict(
        controls=pd.DataFrame(inv),
        neighborhood=pd.DataFrame(grid),
        ages=pd.DataFrame(age_effect(a, q, z, e)),
        sources=pd.DataFrame(source_controls(a, q, z, e)),
        quotes=pd.DataFrame(quotes(a, q)),
    )
