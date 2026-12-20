"""把高板效应拆成成交、分支记忆、时间段和涨停来源。所有删除试验均为事后归因。"""

from __future__ import annotations

from math import comb

import numpy as np
import pandas as pd

from .accounts import MAIN, H, L, V, X, Y, brief, daily, variant
from .prices import high, master, name_at, top_by


def veto(q, mask, key=L):
    return variant(q[key][0], q[key], skip=np.asarray(mask, bool))


def decompose(t):
    """只要成交日期、标的、退出任一不同，就在各自账户按独立成交列示。"""
    cols = ["signal", "buy", "sell", "code", "name", "leg"]
    fields = [
        "stock",
        "account",
        "used",
        "recent",
        "base",
        "multiplier",
        "clock",
        "bid",
        "paid",
        "ask",
        "exit_price",
    ]
    rows = []
    for base, test in ((V, H), (H, L), (L, Y), (Y, X), (L, X), (H, X), (V, X)):
        g = t[base][cols + fields].merge(
            t[test][cols + fields],
            how="outer",
            on=cols,
            suffixes=("_ref", "_test"),
            indicator=True,
            validate="one_to_one",
        )
        g["log_delta"] = np.log1p(g.account_test.fillna(0)) - np.log1p(
            g.account_ref.fillna(0)
        )
        d = 1e-11
        g["effect"] = np.select(
            [
                g._merge == "left_only",
                g._merge == "right_only",
                (g.stock_ref - g.stock_test).abs() > d,
                g.log_delta.abs() > d,
            ],
            ["omitted", "added", "price_or_exit", "exposure"],
            "same",
        )
        g.insert(0, "test", test)
        g.insert(0, "reference", base)
        same = g[(g._merge == "both") & (g.log_delta.abs() > d)]
        if (base, test) == (Y, X):
            assert g.effect.eq("added").sum() == 0 and len(same) == 11
            assert (same.stock_ref == same.stock_test).all() and (
                same.multiplier_test == same.multiplier_ref
            ).all()
            assert (same.base_test == 2 * same.base_ref).all()
        diff = np.log1p(t[test].account).sum() - np.log1p(t[base].account).sum()
        np.testing.assert_allclose(diff, g.log_delta.sum(), atol=1e-11)
        rows.append(g)
    full = pd.concat(rows, ignore_index=True).drop(columns="_merge")
    foot = (
        full.groupby(["reference", "test", "effect"])
        .agg(n=("code", "size"), log_delta=("log_delta", "sum"))
        .reset_index()
    )
    foot["factor_return"] = np.expm1(foot.log_delta)
    return full[~full.effect.eq("same")].reset_index(drop=True), foot


def high_table(z, e, q, a, tr):
    m = z.loc[MAIN:].copy()
    m["signal"] = a.p[a.days >= MAIN, 0] != 0
    for tag in [L, Y, X]:
        f = daily(q[tag])
        m["flat_" + tag] = f.held == 0
        m["ordered_" + tag] = f.order == 1
        m["filled_" + tag] = f.bought.shift(-1, fill_value=0) == 1
    lines = []
    for y, g in m.groupby(m.index // 10000):
        lines.append(
            dict(
                year=y,
                sessions=len(g),
                raw_days=g.all_hi.sum(),
                mature_days=g.old_hi.sum(),
                young_only=g.distinct.sum(),
                top_signals=(g.signal & g.all_hi).sum(),
                primary_flat=(g.signal & g.all_hi & g["flat_" + L]).sum(),
                x_flat=(g.signal & g.all_hi & g["flat_" + X]).sum(),
                primary_hits=(g["filled_" + L] & g.all_hi).sum(),
                changed_orders=(g["ordered_" + Y] & g.distinct).sum(),
                changed_fills=(g["filled_" + Y] & g.distinct).sum(),
                wrong_raw_height=g.board.ne(g.streak).sum(),
                wrong_raw_flag=g.all_hi.ne(high(z.streak).loc[g.index]).sum(),
                wrong_mature_height=g.older_top.ne(g.mature_streak).sum(),
                wrong_mature_flag=g.old_hi.ne(high(z.mature_streak).loc[g.index]).sum(),
                price_diffs=g.board.ne(g.from_price).sum() if y <= 2021 else np.nan,
                price_switch=g.all_hi.ne(high(z.from_price).loc[g.index]).sum()
                if y <= 2021
                else np.nan,
            )
        )
    gone = tr[Y][~tr[Y].buy.isin(tr[X].buy)].copy()
    assert len(gone) == 8 and gone.leg.eq(0).all() and gone.signal.map(z.distinct).all()
    names = master()["names"]
    leaders = []
    for r in gone.itertuples():
        w = z.loc[: r.signal].tail(5)
        top = e[e.day.isin(w.index) & e.height.eq(e.day.map(w.board))]
        assert len(top.day.unique()) == 5
        assert top.price_height.notna().all() and top.price_height.eq(top.height).all()
        for u in top.itertuples():
            leaders.append(
                dict(
                    signal=r.signal,
                    target=r.code,
                    day=u.day,
                    leader=u.ts_code,
                    name=name_at(names, u.ts_code, u.day),
                    listed=u.listing,
                    age=u.age,
                    height=u.height,
                    mature=w.at[u.day, "older_top"],
                    price_height=int(u.price_height),
                    locked=bool(u.locked),
                    initial=(u.age + 1 == u.height),
                    young=u.young,
                )
            )
    leaders = pd.DataFrame(leaders)
    for col in ("ma5", "old5"):
        gone[col] = gone.signal.map(z[col])
    by_day = leaders.groupby(["signal", "day"]).agg(
        young=("young", "all"), locked=("locked", "all"), initial=("initial", "all")
    )
    for key in ("locked", "initial", "young"):
        gone[key + "_days"] = gone.signal.map(by_day.groupby("signal")[key].sum())
    gone["leaders"] = gone.signal.map(
        leaders.groupby("signal").name.agg(lambda v: "、".join(dict.fromkeys(v)))
    )
    return dict(heat=pd.DataFrame(lines), excluded=gone, leaders=leaders)


def episodes(a, q, z):
    """仅把有首名的连续差异段视为一个开关。枚举所有组合，分摊路径交互。"""
    groups = (z.distinct.ne(z.distinct.shift())).cumsum()
    ids = groups.where(z.distinct, -1).to_numpy()
    signals = a.p[:, 0] != 0
    mapping = []
    for i in np.unique(ids[ids > 0]):
        idx = ids == i
        count = (idx & signals).sum()
        mapping.append(
            dict(
                id=i,
                start=a.days[idx][0],
                end=a.days[idx][-1],
                days=idx.sum(),
                signals=count,
                original_fills=int(
                    daily(q[Y])
                    .bought.shift(-1, fill_value=0)
                    .reindex(a.days, fill_value=0)
                    .to_numpy()[idx]
                    .sum()
                ),
            )
        )
    active = [x["id"] for x in mapping if x["signals"]]
    n = len(active)
    assert 0 < n < 14
    flags = np.column_stack([ids == i for i in active])
    contributions = []
    for subset in range(2**n):
        sel = flags[:, (subset & (1 << np.arange(n))) != 0].any(axis=1)
        g = brief(veto(q, z.old_hi.to_numpy() | sel))
        contributions.append(dict(subset=subset, **g))
    total = pd.DataFrame(contributions)
    base = brief(q[Y])
    all_ = brief(q[X])
    for j, k in [(0, base), (-1, all_)]:
        for key in ["gain", "dd", "win", "w", "n"]:
            assert abs(total[key].iloc[j] - k[key]) < 1e-10
    log = np.log1p(total.gain.to_numpy())
    for row in mapping:
        if row["id"] not in active:
            row.update(
                bit=0,
                shapley=0.0,
                relative_if_dropped=0.0,
                gain_if_dropped=all_["gain"],
                dd_if_dropped=all_["dd"],
            )
            continue
        bit = 1 << active.index(row["id"])
        leave = len(log) - 1 - bit
        shap = sum(
            (log[b + bit] - log[b]) / (n * comb(n - 1, b.bit_count()))
            for b in range(len(log))
            if not b & bit
        )
        row.update(
            bit=bit,
            shapley=shap,
            relative_if_dropped=np.expm1(log[leave] - log[-1]),
            gain_if_dropped=total.gain.iloc[leave],
            dd_if_dropped=total.dd.iloc[leave],
        )
    episodes = pd.DataFrame(mapping)
    assert abs(episodes.shapley.sum() - (log[-1] - log[0])) < 1e-11
    return dict(episodes=episodes, subsets=total)


def excluded_top(q, z, e):
    """只删除一只 IPO 的历史涨停记录，每天重新找最大者。降温、选股和其他门保持不变。"""
    names = master()["names"]
    focus = e[e.young & e.height.eq(e.day.map(z.board)) & (e.day >= 20191201)]
    codes = focus.groupby("ts_code").height.max()
    rows = []
    all_ = brief(q[X])
    for code in sorted(codes[codes >= 8].index):
        item = focus[focus.ts_code == code]
        touched = item.day
        new = top_by(e, z.index, mask=(e.ts_code != code) & e.day.isin(touched))
        rem = z.board.where(~z.index.isin(touched), new)
        mask = high(rem)
        diff = mask.ne(z.all_hi) & (z.index >= MAIN)
        assert not (diff & mask).any()
        result = brief(veto(q, mask))
        rows.append(
            dict(
                code=code,
                name=name_at(names, code, item.day.max()),
                listed=item.listing.iloc[0],
                highest=item.height.max(),
                different_days=diff.sum(),
                vs_x=(1 + result["gain"]) / (1 + all_["gain"]) - 1,
                **result,
            )
        )
    return pd.DataFrame(rows)


def analyze(a, q, z, e, transactions):
    change, summary = decompose(transactions)
    return dict(
        changes=change,
        factors=summary,
        **high_table(z, e, q, a, transactions),
        **episodes(a, q, z),
        leave_ipo=excluded_top(q, z, e),
    )
