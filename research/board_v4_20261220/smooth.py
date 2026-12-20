"""探索软减仓。在原组合之上不再加深买价和跳过，保留分支交易历史。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from research.auction_v4_20261219.balance import weighted
from research.auction_v4_20261219.combine import heat_flags
from research.auction_v4_20261219.config import DIRECT
from research.auction_v4_20261219.resilience import quick

from .accounts import MAIN, H, L, V, X, Y, brief, daily, init, variant
from .mechanism import veto
from .prices import high, top_by
from .tests_market import BOUNDS, STARTS, options

WINDOWS = (3, 5, 7, 10)
THRESHOLDS = (10, 11, 12, 13, 14)
HALF = "h_original"
AVG = "h_average"
LIST = (V, H, L, X, HALF, AVG)
CHECK = (V, H, L, X, Y, HALF, AVG, "avg_steady", "avg_R25", "half_steady", "half_R25")


def votes(height):
    prior = pd.Series(height).astype(float)
    scores = np.zeros(len(prior), int)
    for span in WINDOWS:
        total = prior.rolling(span).sum().to_numpy()
        for threshold in THRESHOLDS:
            scores += total >= span * threshold
    return scores


def reduce(a, q, key, strength):
    """原半幅分支单位已取整。对其乘上 [0.5,1] 后再次就近取整，常规档仍是两倍。"""
    return variant(a, q[key], factor=1.0 - np.asarray(strength) / 40.0)


def add(a, q):
    height = a.x.frame.board.astype(float).copy()
    height[a.days < 20110101] = np.nan
    how = votes(height)
    hot = heat_flags(a)[1]
    for k in (H, "R25", "steady"):
        q[AVG if k == H else "avg_" + k] = reduce(a, q, k, how)
        q[HALF if k == H else "half_" + k] = reduce(a, q, k, hot * 20)
    return q


def alternatives(a, q, early):
    keep = (
        H,
        "steady",
        "R25",
        HALF,
        "half_steady",
        "half_R25",
        AVG,
        "avg_steady",
        "avg_R25",
    )
    for key in keep:
        for s, end in (
            [(20110101, None)] if early else [*((j, None) for j in STARTS), *BOUNDS]
        ):
            for mode in ("matched", "direct", "open", "late", "miss"):
                if end and mode != "matched":
                    continue
                yield dict(
                    tag=key,
                    start=s,
                    end_exclusive=end or 0,
                    mode=mode,
                    **brief(q[key], s, mode, end),
                )


def second(e, z):
    # 并列第一时前两名相等。若只有一家涨停，第二名为零。
    head = (
        e.sort_values(["day", "height", "ts_code"], ascending=[True, False, True])
        .groupby("day")
        .head(2)
    )
    top = head[head.duplicated("day")].set_index("day").height
    return top.reindex(z.index, fill_value=0)


def single_source(a, q, z, e):
    rows = []
    max2 = second(e, z)
    old = z.older_top
    h = e[e.young & e.day.ge(20191201) & e.height.eq(e.day.map(z.board))]
    codes = h.groupby("ts_code").height.max()
    new = {
        "all": z.board,
        "second": max2,
        "first_two": (z.board + max2) / 2,
        "mature": old,
        "no_peak_IPOs": top_by(
            e, z.index, mask=~e.ts_code.isin(["003039.SZ", "603290.SH"])
        ),
    }
    for code in sorted(codes[codes >= 8].index):
        new["without_" + code] = z.board.where(
            ~z.index.isin(h[h.ts_code.eq(code)].day), max2
        )
    for name, raw in new.items():
        hard = high(raw).to_numpy()
        changes = (hard != z.all_hi.to_numpy()) & (a.days >= MAIN)
        policies = {
            X: veto(q, hard),
            HALF: reduce(a, q, H, hard * 20),
            AVG: reduce(a, q, H, votes(raw)),
        }
        for tag, item in policies.items():
            for mode in ("matched", "direct"):
                k = brief(item, MAIN, mode)
                if name == "all":
                    orig = brief(q[tag], MAIN, mode)
                    assert abs(orig["gain"] - k["gain"]) < 1e-10
                rows.append(
                    dict(
                        source=name, policy=tag, mode=mode, diff_days=changes.sum(), **k
                    )
                )
    return pd.DataFrame(rows)


def faults(a, q):
    """逐次跳过已成交的一单，重算全部后续机会。单次买单和实际已成交的提价卖单分开报告。"""
    rows = []
    for s, mode in [(MAIN, "matched"), (MAIN, "direct"), (DIRECT, "matched")]:
        for tag in CHECK:
            b, r, _ = q[tag][1]
            log = daily(q[tag], s, mode)
            z = np.zeros((len(a.days), 3))
            for flag, kind, col in [
                (log.bought > 0, "buy", 0),
                ((log.sold > 0) & (log.active > 0) & (log.late < 2), "offer", 2),
            ]:
                for day in log.index[flag]:
                    j = a.days.searchsorted(day)
                    z[j, col] = 1 if col == 0 else 2
                    stats = brief(q[tag], s, mode, shock=z)
                    z[j, col] = 0
                    rows.append(
                        dict(
                            tag=tag,
                            start=s,
                            mode=mode,
                            side=kind,
                            day=day,
                            code=b.x.stocks[abs(int(log.sid.at[day]))],
                            relative=(stats["gain"] + 1) / log.nav.iloc[-1] - 1,
                            **stats,
                        )
                    )
    return pd.DataFrame(rows)


def memory(design, s, mode, window):
    """保持买卖机会固定，仅改变本分支已实现收益的回看笔数。重算账户，并验证没有改变成交。"""
    orig, (b, r, w) = design
    path = daily(design, s, mode)
    histories = [[], []]
    units = w.copy()
    changed = 0
    for row in path[(path.order > 0) | (path.sold > 0)].itertuples():
        if row.sold:
            histories[int(row.sid < 0)].append(row.gain)
        if row.order:
            i = b.days.searchsorted(row.Index)
            hist = histories[int(b.p[i, 0] < 0)]

            def cut(n):
                return (
                    0.5
                    if len(hist) >= n
                    and np.prod(1.0 + np.asarray(hist[-n:])) < 1.0 - 1e-11
                    else 1.0
                )

            new = cut(window)
            old = cut(12)
            assert abs(old * 0.5 * w[i] - row.fraction) < 1e-11
            # 直接重置双档，使两个分支各自只按当时已知的新窗口结果分配，不使用事后乘数。
            units[i] = w[i] * new
            changed += int(new != old)
    u = weighted(orig, units)
    u.p[:, 6] = u.p[:, 5]
    actual = u.frame(s, r, mode)
    np.testing.assert_array_equal(
        actual[["order", "bought", "sold", "gain"]],
        path[["order", "bought", "sold", "gain"]],
    )
    if window == 12:
        np.testing.assert_allclose(path, actual, atol=1e-10)
    return dict(changed=changed, **quick(actual.to_numpy()))


def mechanisms(q):
    out = []
    for s, mode in [(MAIN, "matched"), (MAIN, "direct"), (DIRECT, "matched")]:
        for tag, n in product(CHECK, [8, 10, 11, 12, 13, 14, 16, 10000]):
            out.append(
                dict(start=s, mode=mode, tag=tag, clock=n, **memory(q[tag], s, mode, n))
            )
    return pd.DataFrame(out)


def rolling(a, q, early):
    rows = []
    first = "2011-01-01" if early else "2017-01-01"
    end = pd.Timestamp("2017-01-01" if early else "2026-12-01")
    tags = [k for k in CHECK if k in q]
    for date in pd.date_range(first, end, freq="MS"):
        s = int(date.strftime("%Y%m%d"))
        for length in [12, 24, 36]:
            until = date + pd.DateOffset(months=length)
            if until > end:
                continue
            stop = int(until.strftime("%Y%m%d"))
            for mode in ("matched", "direct"):
                base = brief(q[V], s, mode, stop)
                alt = brief(q[H], s, mode, stop)
                for tag in tags:
                    u = brief(q[tag], s, mode, stop)
                    rows.append(
                        dict(
                            start=s,
                            end_exclusive=stop,
                            months=length,
                            mode=mode,
                            tag=tag,
                            vs_v4=(u["gain"] + 1) / (base["gain"] + 1) - 1,
                            vs_h=(u["gain"] + 1) / (alt["gain"] + 1) - 1,
                            score_v4=u["score"] - base["score"],
                            score_h=u["score"] - alt["score"],
                            dd_v4=u["dd"] - base["dd"],
                            dd_h=u["dd"] - alt["dd"],
                            **u,
                        )
                    )
    return rows


def study(a, q, z, e):
    old, t = init(True)
    add(old, options(old, t, True))
    return dict(
        smooth=pd.DataFrame([*alternatives(a, q, False), *alternatives(old, t, True)]),
        dependence=single_source(a, q, z, e),
        faults=faults(a, q),
        memory=mechanisms(q),
        rolling=pd.DataFrame(rolling(a, q, False) + rolling(old, t, True)),
    )


def detail(a, q, z, e):
    """保持其余规则不变，按不同上市事件统计口径重算整段账户和年度差。"""
    from .accounts import split

    second_max = second(e, z)
    set_ = {
        "all": z.board,
        "mature": z.older_top,
        "two": (z.board + second_max) / 2,
        "second": second_max,
    }
    for key, codes in [
        ("no_003039", ["003039.SZ"]),
        ("no_603290", ["603290.SH"]),
        ("neither", ["003039.SZ", "603290.SH"]),
    ]:
        set_[key] = top_by(e, z.index, mask=~e.ts_code.isin(codes))
    curves = []
    for source, h in set_.items():
        flag = high(h).to_numpy()
        for base, response in [(L, "skip"), (L, "half"), (H, "skip"), (H, "half")]:
            if response == "skip":
                design = veto(q, flag, base)
            else:
                design = variant(
                    q[base][0],
                    q[base],
                    factor=np.where(flag, 0.5, 1.0),
                    exact=base == L,
                )
            for mode in ("matched", "direct"):
                alt = daily(design, MAIN, mode)
                ref = daily(q[base], MAIN, mode)
                if source == "all":
                    name = {
                        (L, "skip"): X,
                        (H, "skip"): "x_original",
                        (L, "half"): "L50H_hybrid",
                        (H, "half"): HALF,
                    }[base, response]
                    np.testing.assert_allclose(
                        alt, daily(q[name], MAIN, mode), atol=1e-10
                    )
                for new, old in zip(
                    split(alt, "trial"), split(ref, "control"), strict=True
                ):
                    assert new["year"] == old["year"]
                    row = dict(
                        base=base,
                        response=response,
                        source=source,
                        mode=mode,
                        year=old["year"],
                    )
                    for col in ("w", "n", "win", "gain", "dd", "cumulative"):
                        row[col] = new[col]
                        row["prior_" + col] = old[col]
                        row["change_" + col] = new[col] - old[col]
                    curves.append(row)
    return pd.DataFrame(curves)
