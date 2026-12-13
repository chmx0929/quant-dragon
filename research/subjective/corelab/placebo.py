"""把同一波段的角色整体换给非角色股票，保留角色重叠、获取时点和后续出入池规则。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd
from numba import njit

from . import account
from .census import evidence
from .common import AGE, END, OUT, PERIODS, PRIMARY, period, read, save
from .control import selection_index, tape
from .grid import cache, compact, init, single_params


def draw_pool(p, member, claims, seed, reps):
    """预计算每轮的可选成员与随机序列。无放回替代，只用当轮已有正收益的非角色成员。"""
    by_wave = defaultdict(dict)
    for kind, g, s, b, t, j, bits, _ in claims:
        by_wave[t, g, s, b][j] = bits
    rng = np.random.default_rng(seed)
    records = []
    randoms = []
    shortage = 0
    for (t, g, s, b), roles in sorted(by_wave.items()):
        # 这两种动量行情的终点都是确认日。
        if b != t:
            raise ValueError("本对照只适用于动量行情")
        jj = np.where((member[t] == g) & p.available[t])[0]
        ok = ((member[s : b + 1, jj] == g) & p.available[s : b + 1, jj]).all(axis=0)
        move = p.adj[b, jj] / p.adj[s, jj] - 1
        other = jj[ok & (move > 1e-12) & ~np.isin(jj, list(roles))]
        picked = np.full((reps + 1, len(roles)), -1, dtype=np.int32)
        picked[0] = list(roles)
        if len(other):
            loc = np.argsort(rng.random((reps, len(other))), axis=1)[:, : len(roles)]
            picked[1:, : loc.shape[1]] = other[loc]
        if len(roles) > len(other):
            shortage += len(roles) - len(other)
            # 名额不足时每个原始角色等概率缺席，不能优先最先遍历到的角色。
            for trial in range(1, len(picked)):
                rng.shuffle(picked[trial])
        randoms.append(picked)
        records.extend((t, g, bits) for bits in roles.values())
    return (
        np.asarray(records, np.int32),
        np.concatenate(randoms, axis=1),
        dict(
            waves=len(by_wave),
            claims=len(records),
            shortage=shortage,
            seed=seed,
            draws=reps,
        ),
    )


@njit(cache=True)
def assignments(selection, events, member, flag, index, bits, age1, age2):
    """先将一整批身份按确认日落库。以后任何新身份均会覆盖旧身份。"""
    until = np.full(member.shape[1], len(member), np.int32)
    out = np.empty((len(selection) * (age2 - age1 + 1), 3), np.int32)
    k = 0
    for i in range(len(selection) - 1, -1, -1):
        j = selection[i]
        if j < 0:
            continue
        t, g, role = events[i, 0], events[i, 1], events[i, 2]
        last = min(until[j], t + age2 + 1)
        until[j] = t
        if (role & bits) == 0:
            continue
        for d in range(t, last):
            if member[d, j] != g:
                break
            if d >= t + age1 and flag[d, j] and np.isfinite(index[d, g]):
                out[k, 0] = d
                out[k, 1] = j
                out[k, 2] = g
                k += 1
    return out[:k].copy()


def placebo(threads=8):
    evidence()
    paths = read(OUT / "consistency.json")["paths"]
    p, z = init(END, threads)
    results = []
    stats = {}
    for src in PRIMARY:
        arch = cache(p, src)
        rows, claims, index, _ = arch
        market = z, account.segments(index)
        mem = tape(p, src, arch)
        for label, v in paths.items():
            rule = v["rule"]
            sub = claims[claims[:, 0] == rule["event"]]
            events, choices, meta = draw_pool(p, mem, sub, 176921, 256)
            stats[src + "_" + label] = meta
            params = single_params(rule)
            keep = ((p.flags & (1 << rule["entry"])) > 0) & p.available
            bits = {0: 15, 3: 4}[rule["role"]]

            def measure(built, trial):
                for w in ("long", "review"):
                    val, _, _ = account.run(
                        params,
                        p,
                        period(p.days, *PERIODS[w]),
                        market,
                        index,
                        built,
                        True,
                    )
                    results.append(
                        dict(
                            source=src,
                            strategy=label,
                            period=w,
                            trial=trial,
                            win=val[4] * 100 / val[3] if val[3] else None,
                            **dict(zip(account.FIELDS, val, strict=True)),
                        )
                    )

            for i, selected in enumerate(choices):
                rec = assignments(
                    selected, events, mem, keep, index, bits, *AGE[rule["age"]]
                )
                built = selection_index(rec, p, rule["rank"])
                if i == 0:
                    np.testing.assert_array_equal(
                        built[0], compact(p, rows, index, rule)[0][:, :3]
                    )
                measure(built, i)
            # 去掉行情与角色约束，只看当天相同的价格条件、排序、仓位和退出规则。
            d, j = np.nonzero(keep & (mem >= 0) & (p.days[:, None] >= "20220104"))
            g = mem[d, j]
            rec = np.column_stack([d, j, g]).astype(np.int32)
            rec = rec[np.isfinite(index[d, g])]
            measure(selection_index(rec, p, rule["rank"]), -1)
            by = rows[rows[:, 3] == rule["event"]]
            without = np.ones_like(keep)
            without[by[:, 0], by[:, 1]] = False
            rec = rec[without[rec[:, 0], rec[:, 1]]]
            measure(selection_index(rec, p, rule["rank"]), -2)
            print(src, label, meta, flush=True)
    df = pd.DataFrame(results)
    df.to_csv(OUT / "placebo.csv", index=False, encoding="utf-8-sig")
    save(OUT / "placebo.json", stats)
    rows = []
    for (src, label, w), a in df.groupby(["source", "strategy", "period"]):
        r = a[a.trial > 0]
        actual = float(a[a.trial == 0].total.iloc[0])
        rows.append(
            dict(
                source=src,
                strategy=label,
                period=w,
                actual=actual,
                market=float(a[a.trial == -1].total.iloc[0]),
                noncore=float(a[a.trial == -2].total.iloc[0]),
                random_median=r.total.median(),
                p05=r.total.quantile(0.05),
                p95=r.total.quantile(0.95),
                pct_below=(r.total < actual - 1e-8).mean() * 100,
                random_win=r.win.median(),
                random_trades=r.closed.median(),
            )
        )
    pd.DataFrame(rows).to_csv(
        OUT / "placebo_summary.csv", index=False, encoding="utf-8-sig"
    )
