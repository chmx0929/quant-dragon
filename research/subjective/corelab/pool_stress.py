"""只改变行情定义，检验近期结果是否取决于碰巧的行业涨幅阈值。保留全部对照，不按结果换参数。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from . import account
from .census import evidence
from .common import CHECK, END, OUT, PERIODS, PRIMARY, period, read
from .control import selection_index, tape
from .grid import cache, compact, init, single_params
from .placebo import assignments
from .waiting import confirmations

DESIGN = {
    0: ((2, 3, 4), (4, 5, 6), (1, 2, 3), (4, 5, 6)),
    1: ((8, 10, 12), (7, 8, 9), (2, 3, 4), (8, 10, 12)),
}


def roles(p, member, path, g, start, stop):
    """从在册股票直接重建四个得分，用独立排序核验原池。"""
    cols = np.where((member[stop] == g) & p.available[stop])[0]
    window = slice(start, stop + 1)
    ok = (member[window, cols] == g) & p.available[window, cols]
    eligible = cols[ok.all(axis=0)]
    if len(eligible) < 6:
        return []
    prices = p.close[window, eligible] * p.factor[window, eligible]
    group = path[window, g]
    gain = prices[-1] / prices[0] - 1
    relative = (group[-1] / group[0] - 1) * 0.5
    cond = gain >= relative - 1e-12
    split = (stop - start) * 2 // 3
    residual = prices[-1] / prices[split] - group[-1] / group[split]
    late = (prices[split] / prices[0] <= group[split] / group[0] + 1e-12) & (
        residual > 1e-12
    )
    jumps = np.zeros(len(eligible))
    for i in range(1, len(group)):
        jumps += np.maximum(prices[i] / prices[i - 1] - group[i] / group[i - 1], 0) ** 2
    amounts = p.amount[start + 1 : stop + 1, eligible].sum(axis=0) / (stop - start)
    chosen = {}
    for mask, values, bit in (
        (gain > 1e-12, gain, 1),
        (cond, amounts, 2),
        (cond, jumps, 4),
        (cond & late, residual, 8),
    ):
        if mask.any():
            winner = eligible[mask][
                np.argsort(-np.round(values[mask], 12), kind="stable")[0]
            ]
            chosen[winner] = chosen.get(winner, 0) | bit
    return [(stop, g, j, flags) for j, flags in chosen.items()]


def events(p, member, index, n, low, excess):
    gain = index[n:] / index[:-n] - 1
    lead = gain - (p.market[n:] / p.market[:-n] - 1)[:, None]
    valid = (
        pd.DataFrame(index).rolling(n + 1, min_periods=n + 1).count().to_numpy()[n:]
        == n + 1
    )
    ii, jj = np.nonzero(
        valid & (gain >= low / 100 - 1e-12) & (lead >= excess / 100 - 1e-12)
    )
    return [
        (d + n, g, gain[d, g], lead[d, g], roles(p, member, index, g, d, d + n))
        for d, g in zip(ii, jj, strict=True)
    ]


def choose(seg, shape, cut, edge, spacing):
    trigger = np.zeros(shape, bool)
    last = np.full(shape[1], -spacing, int)
    out = []
    for t, g, gain, relative, items in seg:
        if (
            gain >= cut / 100 - 1e-12
            and relative >= edge / 100 - 1e-12
            and t - last[g] >= spacing
        ):
            trigger[t, g] = True
            out.extend(items)
            last[g] = t
    return trigger, np.asarray(out, np.int32).reshape(-1, 4)


def perturb(p, z, src, arch, rules):
    rows, claims, index, _ = arch
    mem = tape(p, src, arch)
    actual = confirmations(p, index)
    market = z, account.segments(index)
    base = pd.concat(
        [
            pd.read_csv(OUT / f"{k}.csv")
            for k in ("descriptive", "consistent_stats", "wave_stats")
        ]
    )
    base = base.set_index(["source", "strategy", "period"])
    intervals = {w: period(p.days, *PERIODS[w]) for w in ("long", "review")}
    for ev, options in DESIGN.items():
        look, growth, relative, gap = options
        original = tuple(v[1] for v in options)
        vintage = claims[claims[:, 0] == ev]
        expected = sorted(map(tuple, vintage[:, [4, 1, 5, 6]]))
        keep = {
            tag: rules[tag]["rule"]
            for tag in CHECK
            if rules[tag]["rule"]["event"] == ev
        }
        masks = {
            v["entry"]: p.available & ((p.flags & (1 << v["entry"])) > 0)
            for v in keep.values()
        }
        for n in look:
            seg = events(p, mem, index, n, min(growth), min(relative))
            for rise, edge, spacing in product(growth, relative, gap):
                wave, records = choose(seg, index.shape, rise, edge, spacing)
                center = (n, rise, edge, spacing) == original
                if center:
                    np.testing.assert_array_equal(wave, actual[ev])
                    np.testing.assert_array_equal(sorted(map(tuple, records)), expected)
                pool = {}
                for tag, r in keep.items():
                    bit = {0: 15, 1: 1, 3: 4}[r["role"]]
                    if r["age"] != 3 or r["rank"] != 3:
                        raise ValueError("本轮只核对低波动和 61 至 250 日龄")
                    if bit not in pool:
                        rec = assignments(
                            records[:, 2],
                            records[:, [0, 1, 3]],
                            mem,
                            masks[r["entry"]],
                            index,
                            bit,
                            61,
                            250,
                        )
                        pool[bit] = selection_index(rec, p, r["rank"])
                    book = pool[bit]
                    if center:
                        np.testing.assert_array_equal(
                            book[0], compact(p, rows, index, r)[0][:, :3]
                        )
                    for w, bounds in intervals.items():
                        val, _, _ = account.run(
                            single_params(r),
                            p,
                            bounds,
                            market,
                            index,
                            book,
                            True,
                            wave=wave if tag == "wave" else None,
                        )
                        row = dict(zip(account.FIELDS, val, strict=True))
                        if center:
                            target = base.loc[(src, tag, w)]
                            for k in ("total", "dd", "closed", "wins", "open"):
                                np.testing.assert_allclose(
                                    row[k], target[k], rtol=0, atol=1e-7
                                )
                        yield dict(
                            strategy=tag,
                            source=src,
                            period=w,
                            n=n,
                            rise=rise,
                            edge=edge,
                            spacing=spacing,
                            claims=len(records),
                            center=center,
                            win=100 * val[4] / val[3] if val[3] else None,
                            **row,
                        )
            print(src, ev, n, "行情门槛对照完成", flush=True)


def pool_stress(threads=8):
    evidence()
    paths = {
        **read(OUT / "leaders.json")["paths"],
        **read(OUT / "consistency.json")["paths"],
        "wave": read(OUT / "wave_leader.json"),
    }
    p, z = init(END, threads)
    df = pd.DataFrame(
        [row for src in PRIMARY for row in perturb(p, z, src, cache(p, src), paths)]
    )
    rows = []
    for (tag, w), tab in df.groupby(["strategy", "period"]):
        a = tab.pivot(
            index=["n", "rise", "edge", "spacing"], columns="source", values="total"
        )
        if a.shape != (81, 2) or a.isna().any().any():
            raise ValueError("行业定义对照不全")
        row = dict(
            strategy=tag,
            period=w,
            scenarios=len(a),
            both_positive=int((a.min(axis=1) > 0).sum()),
        )
        for src in PRIMARY:
            for q, label in ((0.1, "p10"), (0.5, "median"), (0.9, "p90")):
                row[src + "_" + label] = a[src].quantile(q)
            row[src + "_win"] = tab[tab.source == src].win.median()
            row[src + "_dd"] = tab[tab.source == src].dd.median()
        rows.append(row)
    df.to_csv(OUT / "event_variants.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(rows).to_csv(
        OUT / "event_summary.csv", index=False, encoding="utf-8-sig"
    )
