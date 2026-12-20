"""扩展。在风险因子和次仓条件之间做交叉，分开报告主仓、增量与跨时段选择。"""

from __future__ import annotations

from math import ceil

import numpy as np
import pandas as pd

from . import tilts
from .engine import grid, sim
from .priority import CAPS, CORE, SCALES, N, smooth_size, view
from .rules import D2, FILTER, STRESS
from .search import PERIODS
from .universe import ACT, G

MODES = (
    None,
    ("marketAmt60", 1, 0.3),
    ("marketAmt20", 1, 0.3),
    ("amount", 1, 0.3),
    ("gapmin40", 1, 0.3),
    ("market_up", 1, 0.3),
    ("leg", -1, 0.15),
    ("risk_mix", 1, 0.30),
)
# 补充仓同主仓报价或设置 1 至 4 日不同期限、压价、追踪，可与主仓仓位/市场信号独立调配。
EXITS = (0, 1, 2, 3, 5, 7, 9, 10, 11, 12, 13)
TESTS = (
    0,
    5,
    6,
    11,
    12,
    14,
    16,
    20,
    21,
    22,
    23,
    24,
    26,
    27,
    28,
    29,
    30,
    31,
    32,
    33,
    34,
    35,
)
MASTER = {
    k: CORE[k]
    for k in ("S", "D2", "W", "A", "Safety", "WK14", "DK", "SK", "Dflat", "WKflat")
}
MASTER.update(KB=CORE["WK14"]._replace(br=20), KS=CORE["SK"]._replace(trail=2))


def catalog(f):
    z = tilts.series(f)
    source = []
    names = []
    for tag, r in MASTER.items():
        for k in MODES:
            source.append(r if k is None else tilts.apply(r, z.index(k), f))
            names.append(tag)
    return source, names


def create(f):
    pool, names = catalog(f)
    heads = []
    mother = []
    for c, r in enumerate(pool):
        for test in TESTS:
            for sale in EXITS:
                for gate in (-1, 1 if r.gate != 1 else 2):
                    heads.append(
                        r._replace(
                            rooms=2,
                            priority=1,
                            test=test,
                            secondary=sale,
                            second_gate=gate,
                        )
                    )
                    mother.append(c)
    z = np.repeat(np.asarray(heads, float), N, axis=0)
    z[:, 11:13] = np.tile([(c, s) for c in CAPS for s in SCALES], (len(heads), 1))
    return pool, names, z, np.repeat(np.array(mother, dtype="i4"), N)


def single(r):
    return r._replace(
        rooms=1, cap=0.625, addon=1.0, test=0, secondary=0, priority=0, second_gate=-1
    )


def label(r, f):
    risk, factor, sign, level = tilts.decode(r.weight, f)
    return dict(
        gate=ACT[r.gate],
        scheme=risk,
        factor=factor,
        direction=sign,
        level=level,
        rooms=r.rooms,
        cap=r.cap,
        addon=r.addon,
        test=FILTER[r.test],
        exit2=r.secondary,
        gate2="parent" if r.second_gate == -1 else ACT[r.second_gate],
    )


def efficiency(x, days):
    score, gain, dd, win, n, _, sr = x[:, :7].T
    down, mu = x[:, 11:13].T
    return (
        0.50 * sr
        + 0.25 * score
        + 0.10 * mu / (down + 0.03)
        + 0.10 * np.log1p(gain) * 242.0 / days / (dd + 0.05)
        + 1.5 * ((n * win + 5.0) / (n + 10.0) - 0.5)
        - dd
    )


def run(a, f, save=None, witness=None):
    t = a.tape
    pool, names, b, parent = create(f)
    small = np.array(pool, float)
    ids = []
    samples = []
    replay = []
    take = {}
    choices = {}
    common = np.ones(len(b), bool)
    low = np.full(len(b), np.inf)
    primary = np.full(len(pool), np.inf)
    col = np.r_[np.arange(11), 18, 19]
    for period, (s, e) in PERIODS.items():
        lo, hi = t.day.searchsorted([s, e or 20990101])
        n = hi - lo
        reps = ceil(3 * n / 242)
        active = np.ones(len(b), bool)
        goal = np.full(len(b), np.inf)
        single_score = np.full(len(pool), np.inf)
        edge = np.full(len(b), np.inf)
        for m, mode in enumerate(STRESS):
            x = grid(t, b, lo, hi, m, col)
            first = grid(t, small, lo, hi, m, col)
            if witness is not None:
                witness.linked(period, mode, x)
            raw = efficiency(x, n)
            comp = efficiency(first, n)
            base = comp[pool.index(D2)]
            goal = np.minimum(goal, raw - base)
            single_score = np.minimum(single_score, comp - base)
            edge = np.minimum(edge, raw - comp[parent])
            active &= x[:, 4] >= ceil(8 * n / 242)
            if m == 0:
                main = x
                active &= (x[:, 9] >= reps) & (x[:, 10] >= reps)
            del x
        avg = smooth_size(goal)
        if period in ("Full", "Reg", "Recent"):
            low = np.minimum(low, goal)
            common &= active
            primary = np.minimum(primary, single_score)
        if save is not None:
            save(period, goal, active, avg, edge, main)
        assert active.any()
        saved = {
            "Together": np.argmax(np.where(active, avg, -np.inf)),
            "Delta": np.argmax(np.where(active, smooth_size(edge), -np.inf)),
            "BestVol": np.argmax(np.where(active, main[:, 6], -np.inf)),
            "Rich": np.argmax(np.where(active, main[:, 1], -np.inf)),
        }
        # 只用当段已见的数据重选 S 类实质多仓和 K 类单仓，另对静态双账户做时间检验。
        family_s = np.array(names)[parent] == "S"
        saved["TrainS"] = np.argmax(np.where(active & family_s, avg, -np.inf))
        ks = int(np.argmax(np.where(small[:, 7] == 1, single_score, -np.inf)))
        choices[period, "TrainK"] = pool[ks]
        ids.append(
            dict(
                window=period,
                by="TrainK",
                id=ks,
                parent=names[ks],
                cases=len(pool),
                eligible=int((small[:, 7] == 1).sum()),
                efficient=single_score[ks],
                local=single_score[ks],
                increment=0.0,
                **label(pool[ks], f),
            )
        )
        if period == "Reg":
            for test in TESTS:
                use = b[:, 13] == test
                v = use & active
                samples.append(
                    dict(
                        test=FILTER[test],
                        size=int(use.sum()),
                        active=int(v.sum()),
                        median_add=np.median(main[use, 9]),
                        median_gain=np.median(main[use, 1]),
                        median_eff=np.median(edge[use]),
                        positive=int((v & (edge > 1.0e-10)).sum()),
                        max_sharpe=main[v, 6].max() if v.any() else None,
                    )
                )
            for tag in ("D2", "W", "S", "Safety"):
                select = np.array(names)[parent] == tag
                saved["Only" + tag] = np.argmax(np.where(active & select, avg, -np.inf))
        for key, ix in saved.items():
            assert active[ix]
            j = parent[ix]
            r = view(b[ix])
            assert single(r) == pool[j]
            choices[period, key] = r
            ids.append(
                dict(
                    window=period,
                    by=key,
                    id=ix,
                    parent=names[j],
                    cases=len(b),
                    eligible=int(active.sum()),
                    efficient=goal[ix],
                    local=avg[ix],
                    increment=edge[ix],
                    **label(r, f),
                )
            )
        j = int(single_score.argmax())
        choices[period, "Solo"] = pool[j]
        ids.append(
            dict(
                window=period,
                by="Solo",
                id=j,
                parent=names[j],
                cases=len(pool),
                eligible=len(pool),
                efficient=single_score[j],
                local=single_score[j],
                increment=0.0,
                **label(pool[j], f),
            )
        )
        print("联动", period, len(b), int(active.sum()), flush=True)
    avg = smooth_size(low)
    idx = int(np.argmax(np.where(common, avg, -np.inf)))
    assert common[idx]
    points = {"All": idx}
    for tag in ("D2", "W", "S", "Safety"):
        ok = common & (np.array(names)[parent] == tag)
        assert ok.any()
        points["All" + tag] = int(np.argmax(np.where(ok, avg, -np.inf)))
    for name, i in points.items():
        r = view(b[i])
        choices["Across", name] = r
        ids.append(
            dict(
                window="Across",
                by=name,
                id=i,
                parent=names[parent[i]],
                cases=len(b),
                eligible=int(common.sum()),
                efficient=low[i],
                local=avg[i],
                increment=np.nan,
                **label(r, f),
            )
        )
    j = int(np.argmax(primary))
    choices["Across", "Base"] = pool[j]
    for tag in (
        "Together",
        "Solo",
        "Delta",
        "BestVol",
        "Rich",
        "OnlyS",
        "OnlyD2",
        "OnlyW",
        "OnlySafety",
    ):
        take["Mix" + tag] = choices["Reg", tag]
    for tag in (*points, "Base"):
        take["Mix" + tag] = choices["Across", tag]
    for tag in ("Together", "Solo", "Delta", "TrainS", "TrainK"):
        take["Roll" + tag] = {
            i: choices[k, tag]
            for i, k in zip(
                [G, 20250101, 20260101], ["Pre", "Post24", "Post25"], strict=True
            )
        }
    for key, r in take.items():
        if isinstance(r, dict):
            continue
        for start in (20200101, G, 20250116):
            for mode in STRESS:
                for use, design in ((False, single(r)), (True, r)):
                    replay.append(
                        dict(
                            tag=key,
                            origin=start,
                            mode=mode,
                            include=use,
                            **sim(t, design, start, mode, keep=False),
                        )
                    )
    return dict(
        linked=pd.DataFrame(ids),
        linked_filters=pd.DataFrame(samples),
        linked_pairs=pd.DataFrame(replay),
    ), take
