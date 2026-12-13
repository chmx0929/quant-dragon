"""事后反证。分类延迟、逐日截断、时段分解和同日配对均不用于提升冻结名次。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import ledger
from .census import evidence
from .common import (
    CHECK,
    END,
    OUT,
    PERIODS,
    PRIMARY,
    SELECT_END,
    TRAIN_END,
    period,
    read,
)
from .evidence import account_dir
from .grid import cache, compact, init
from .pipeline import verify_prefix
from .robust import summarize
from .sectors import build_pool
from .waiting import confirmations


def day_effects(trials=10000):
    """按入场日等权，配对差异按连续四个有配对的入场日成块抽样。只对可配可成交的部分有效。"""
    rows = []
    pairs = pd.read_csv(OUT / "pairs.csv")
    for (src, label, w), df in pairs.groupby(["source", "strategy", "period"]):
        both = df.dropna(subset=["ret", "other"])
        by = (
            both.assign(gap=both.ret - both.other)
            .groupby("entry")
            .gap.mean()
            .to_numpy()
        )
        if len(by) == 0:
            continue
        n = len(by)
        rng = np.random.default_rng(20261213)
        ix = (
            rng.integers(n, size=(trials, (n + 3) // 4))[:, :, None] + np.arange(4)
        ) % n
        dist = by[ix.reshape(trials, -1)[:, :n]].mean(axis=1)
        rows.append(
            dict(
                source=src,
                strategy=label,
                period=w,
                matched_fills=len(both),
                days=n,
                mean_pp=by.mean(),
                median_pp=np.median(by),
                p025=np.quantile(dist, 0.025),
                p975=np.quantile(dist, 0.975),
                trials=trials,
            )
        )
    return pd.DataFrame(rows)


def split_session(p, nav, trades, left):
    """仅用于全部按开盘到下一开盘持有、不同批次不重叠的账户。现金计入两段净值。"""
    rows = []
    for d in sorted({x["entry"] for x in trades}):
        group = [x for x in trades if x["entry"] == d]
        if any(x["exit"] != d + 1 for x in group) or d == left:
            raise ValueError("无法分解为一日及隔夜")
        i = d - left
        if nav[i - 1, 2] or nav[i + 1, 2]:
            raise ValueError("相邻批次重叠")
        before = nav[i - 1, 0]
        at_close = nav[i, 0]
        next_open = nav[i + 1, 0]
        intraday = at_close / before
        overnight = next_open / at_close
        rows.append(
            dict(
                entry=p.days[d],
                exit=p.days[d + 1],
                weekday=p.weekday[d],
                fills=len(group),
                in_day=100 * (intraday - 1),
                overnight=100 * (overnight - 1),
                total=100 * (next_open / before - 1),
            )
        )
    df = pd.DataFrame(rows)
    day, gap, both = [
        100 * ((1 + df[k] / 100).prod() - 1) for k in ("in_day", "overnight", "total")
    ]
    np.testing.assert_allclose(both, 100 * (nav[-1, 0] - 1), rtol=0, atol=1e-8)
    np.testing.assert_allclose(
        (1 + day / 100) * (1 + gap / 100), nav[-1, 0], rtol=0, atol=1e-9
    )
    return df, dict(
        days=len(df),
        profitable_days=int((df.total > 1e-8).sum()),
        in_day=day,
        overnight=gap,
        total=both,
        monday=int(df.loc[df.weekday == 1, "fills"].sum()),
        fills=len(trades),
    )


def repeat_prefix(p, archive, src, paths, threads):
    """重新从历史前缀构建五套候选，将确认记录、筛选和净值与连续账户对应段比较。"""
    full = {}
    for k in CHECK:
        full[k] = compact(p, archive[0], archive[2], paths[k]["rule"])[0]
    for cutoff in (TRAIN_END, SELECT_END):
        verify_prefix(p, src, cutoff, False)
        sub, _ = init(cutoff, threads)
        old = cache(sub, src)
        bounds = period(sub.days, PERIODS["long"][0], cutoff)
        n = len(sub.days)
        np.testing.assert_array_equal(sub.gates, p.gates[:, :n])
        events = confirmations(sub, old[2])
        for k in CHECK:
            rule = paths[k]["rule"]
            book = compact(sub, old[0], old[2], rule)[0]
            compare = full[k][full[k][:, 0] < n]
            np.testing.assert_array_equal(book[:, :7], compare[:, :7])
            np.testing.assert_array_equal(old[1][book[:, 7]], archive[1][compare[:, 7]])
            nav = ledger.replay(
                sub,
                old[2],
                book,
                rule,
                bounds,
                wave=events[rule["event"]] if k == "wave" else None,
            )[0]
            trace = pd.read_csv(account_dir(k, src, "long") / "nav.csv").nav.to_numpy()[
                : len(nav)
            ]
            np.testing.assert_allclose(trace, nav[:, 0], atol=1e-9, rtol=0)
            yield dict(
                source=src,
                strategy=k,
                cutoff=cutoff,
                candidates=len(book),
                days=len(nav),
                max_error=np.max(np.abs(trace - nav[:, 0])),
            )
        del sub, old


def challenge(threads=8):
    evidence()
    p, _ = init(END, threads)
    paths = {
        **read(OUT / "leaders.json")["paths"],
        **read(OUT / "consistency.json")["paths"],
    }
    paths["wave"] = read(OUT / "wave_leader.json")
    day_effects().to_csv(
        OUT / "matched_intervals.csv", encoding="utf-8-sig", index=False
    )
    quotes = np.isfinite(p.close)
    for k in ("high", "low", "open", "pre_close", "amount", "factor"):
        if not np.all(getattr(p, k)[quotes] > 0):
            raise ValueError(f"{k} 缺失或非正")
    results = []
    prefixes = []
    sessions = []
    parts = []
    for src in PRIMARY:
        archive = cache(p, src)
        prefixes.extend(repeat_prefix(p, archive, src, paths, threads))
        ref = {}
        for lag in (1, 5, 20):
            delayed = build_pool(p, src, extra_lag=lag - 1)
            if lag == 1:
                for a, b in zip(archive[:3], delayed[:3], strict=True):
                    np.testing.assert_array_equal(a, b)
            events = confirmations(p, delayed[2])
            for tag in CHECK:
                rule = paths[tag]["rule"]
                book = compact(p, delayed[0], delayed[2], rule)[0]
                for w in ("long", "review"):
                    bounds = period(p.days, *PERIODS[w])
                    ticks, tr, _, _ = ledger.replay(
                        p,
                        delayed[2],
                        book,
                        rule,
                        bounds,
                        wave=events[rule["event"]] if tag == "wave" else None,
                    )
                    key = dict(source=src, strategy=tag, period=w)
                    fills = {(h["stock"], h["entry"]) for h in tr}
                    if lag == 1:
                        ref[tag, w] = fills
                        original = pd.read_csv(account_dir(tag, src, w) / "nav.csv")
                        np.testing.assert_allclose(
                            ticks[:, 0], original.nav, rtol=0, atol=1e-9
                        )
                        if tag == "friday":
                            df, row = split_session(p, ticks, tr, bounds[0])
                            parts.append(dict(**key, **row))
                            sessions.append(df.assign(**key))
                    keep = ref[tag, w]
                    results.append(
                        dict(
                            **key,
                            lag=lag,
                            fills=len(fills),
                            same=len(keep & fills),
                            removed=len(keep - fills),
                            added=len(fills - keep),
                            **summarize(ticks[:, 0], tr),
                        )
                    )
            del delayed
            print(src, "名单滞后", lag, "日，复算完成", flush=True)
        del archive
    for label, rows in [
        ("membership_delay", results),
        ("prefix_checks", prefixes),
        ("friday_split", parts),
    ]:
        pd.DataFrame(rows).to_csv(
            OUT / f"{label}.csv", encoding="utf-8-sig", index=False
        )
    pd.concat(sessions, ignore_index=True).to_csv(
        OUT / "friday_sessions.csv", encoding="utf-8-sig", index=False
    )
