"""区分持仓暴露、交易日效应和同日同业表现。按原条件额外做不同交易所的可买名单检查。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import ledger
from .census import evidence
from .common import END, OUT, PERIODS, PRIMARY, period, read
from .control import tape
from .grid import cache, compact, init
from .robust import summarize
from .waiting import confirmations


def peer(p, j, d, index, g, rule, end, wave=None):
    """忽略其他仓位，以同样上限尝试开盘。独立以自己的价格触发退出。"""
    blocked, _ = ledger.tradable(p, d, j, True, rule["limit"])
    if blocked:
        return None
    start = p.open[d, j] * p.factor[d, j]
    h = dict(
        buy=p.open[d, j],
        factor=p.factor[d, j],
        entry=d,
        peak=start,
        group=g,
        signal=d - 1,
    )
    pending = ""
    for i in range(d, end):
        if p.delisted[i, j]:
            return -100.0
        if pending and not ledger.tradable(p, i, j, False)[0]:
            return 100 * (p.open[i, j] * p.factor[i, j] / start - 1)
        h["peak"] = max(h["peak"], p.adj[i, j])
        if not pending:
            pending = ledger.trigger(p, i, j, h, rule["exit"], index)
            if not pending and wave is not None and wave[i, g]:
                pending = "wave"
    return 100 * (p.mark[end - 1, j] / start - 1)


def matched(p, archive, rule, bounds, member, prices, plans, book, depth, wave=None):
    records = []
    for signal, d, rid, j, g, _ in plans:
        # 同一行业，满足完全相同的当日价格条件，且近期没有担任同种行情的角色。
        tests = (member[signal] == g) & p.available[signal] & prices[signal]
        good = (p.flags[signal] & (1 << rule["entry"])) > 0
        options = np.flatnonzero(tests & good & np.isfinite(p.scores[3, signal]))
        row = dict(
            signal=p.days[signal],
            entry=p.days[d],
            code=p.codes[j],
            sector=archive[3]["groups"][g][0],
            options=len(options),
            counterpart="",
            ret=None,
            other=None,
        )
        if len(options) and np.isfinite(p.scores[3, signal, j]):
            # 先最接近20日波动率，再以成交额差和证券代码打破平手。只在买入前一晚决定一次。
            dist = np.abs(p.scores[3, signal, options] - p.scores[3, signal, j])
            amount = np.abs(p.amount[signal, options] / p.amount[signal, j] - 1)
            jj = int(options[np.lexsort((options, amount, dist))[0]])
            if j == jj or book[rid, 0] != signal:
                raise ValueError("配对错误")
            row.update(
                counterpart=p.codes[jj],
                vol_gap=100 * abs(p.scores[3, signal, jj] - p.scores[3, signal, j]),
                depth_gap=100 * abs(depth[signal, jj] - depth[signal, j]),
                ret=peer(p, j, d, archive[2], g, rule, bounds[1], wave),
                other=peer(p, jj, d, archive[2], g, rule, bounds[1], wave),
            )
        records.append(row)
    return pd.DataFrame(records)


def context(threads=8):
    evidence()
    paths = read(OUT / "leaders.json")["paths"]
    paths.update(read(OUT / "consistency.json")["paths"])
    paths["wave"] = read(OUT / "wave_leader.json")
    p, _ = init(END, threads)
    depth = (
        p.adj
        / pd.DataFrame(p.high * p.factor)
        .rolling(250, min_periods=220)
        .max()
        .shift(1)
        .to_numpy()
    )
    split = []
    pairs = []
    peers = []
    benchmarks = []
    for w, time in PERIODS.items():
        left, right, _ = period(p.days, *time)
        for label, b in (("main", p.market), ("sse", p.sse)):
            v = b[left:right] / b[left]
            benchmarks.append(
                dict(
                    period=w,
                    source=label,
                    total=(v[-1] - 1) * 100,
                    dd=(1 - v / np.maximum.accumulate(v)).max() * 100,
                )
            )
    for src in (*PRIMARY, "ths"):
        arch = cache(p, src)
        rows, claims, index, meta = arch
        if src != "ths":
            member = tape(p, src, arch)
        flags = confirmations(p, index)
        for tag in ("frozen", "balanced", "annual", "friday", "wave"):
            r = paths[tag]["rule"]
            wave = flags[r["event"]] if tag == "wave" else None
            if src == "ths":
                for age in range(5):
                    rule = dict(r, age=age)
                    book = compact(p, rows, index, rule)[0]
                    bounds = period(p.days, *PERIODS["short"])
                    nav, tr, _, _ = ledger.replay(
                        p, index, book, rule, bounds, wave=wave
                    )
                    split.append(
                        dict(
                            source=src,
                            strategy=tag,
                            period="short",
                            universe=f"age_{age}",
                            **summarize(nav[:, 0], tr),
                        )
                    )
                continue
            noncore = np.ones_like(p.available)
            sub = rows[rows[:, 3] == r["event"]]
            noncore[sub[:, 0], sub[:, 1]] = False
            book = compact(p, rows, index, r)[0]
            for w in ("long", "review"):
                bounds = period(p.days, *PERIODS[w])
                for side in ("all", "SH", "SZ"):
                    subset = (
                        book
                        if side == "all"
                        else book[np.char.endswith(p.codes[book[:, 1]], side)]
                    )
                    nav, tr, plans, _ = ledger.replay(
                        p, index, subset, r, bounds, wave=wave
                    )
                    split.append(
                        dict(
                            source=src,
                            strategy=tag,
                            period=w,
                            universe=side,
                            **summarize(nav[:, 0], tr),
                        )
                    )
                    if side != "all":
                        continue
                    paired = matched(
                        p, arch, r, bounds, member, noncore, plans, book, depth, wave
                    )
                    usable = paired.dropna(subset=["ret", "other"])
                    bydate = usable.groupby("entry")[["ret", "other"]].mean()
                    ret = usable.ret - usable.other
                    byday = bydate.ret - bydate.other
                    peers.append(
                        dict(
                            source=src,
                            strategy=tag,
                            period=w,
                            orders=len(plans),
                            matched=int((paired.options > 0).sum()),
                            executed=len(usable),
                            days=len(byday),
                            core=usable.ret.mean(),
                            control=usable.other.mean(),
                            diff=ret.mean(),
                            per_day=byday.mean(),
                            win=100 * (ret > 0).mean(),
                            median=ret.median(),
                            excluding_best_day=byday.drop(byday.idxmax()).mean()
                            if len(byday) > 1
                            else None,
                        )
                    )
                    pairs.append(paired.assign(source=src, strategy=tag, period=w))
        print(src, "按市场及同题对照已核对", flush=True)
    pd.DataFrame(benchmarks).to_csv(
        OUT / "benchmark.csv", index=False, encoding="utf-8-sig"
    )
    pd.DataFrame(split).to_csv(OUT / "transfer.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(peers).to_csv(OUT / "matches.csv", index=False, encoding="utf-8-sig")
    pd.concat(pairs, ignore_index=True).to_csv(
        OUT / "pairs.csv", index=False, encoding="utf-8-sig"
    )
