"""先定时窗，再从 1220346 组找稳健邻域。评分只读取窗内已见净值和实际平仓。"""

from __future__ import annotations

from math import ceil
from time import monotonic

import numpy as np
import pandas as pd

from .engine import FIELDS, grid, sim
from .rules import D2, NA, NQ, REF, SIZE, STRESS, TICKS, pack, space, unpack
from .universe import MAIN, OLD, START, G, R

PERIODS = dict(
    Pre=(START, 20230101),
    Post24=(G, 20250101),
    Post25=(G, 20260101),
    Reg=(G, 0),
    Full=(MAIN, 0),
    Recent=(R, 0),
)
FOCUS = ("Single", "Multi", "Active", "Total", "Risk", "Top")


def smooth(x):
    """在报价、持有和跟踪六维网格上等权平均中心及一步近邻。"""
    y = x.reshape(NA, *(len(k) for k in TICKS))
    score = y.copy()
    count = np.ones_like(y)
    for axis in range(1, 7):
        u = (slice(None),) * axis + (slice(1, None),)
        v = (slice(None),) * axis + (slice(None, -1),)
        score[v] += y[u]
        score[u] += y[v]
        count[u] += 1
        count[v] += 1
    return (score / count).ravel()


def adj(i):
    a, b = divmod(i, NQ)
    yield i
    for k in (1, 3, 9, 27, 81, 243):
        m = b // k % 3
        if m > 0:
            yield i - k
        if m < 2:
            yield i + k


def summaries(same, filters, x, m):
    q = []
    for name, variants in filters.items():
        for label, allow in variants:
            if not np.any(allow):
                continue
            scores = same[allow]
            q.append(
                dict(
                    axis=name,
                    level=label,
                    cases=len(scores),
                    median=np.median(scores),
                    q90=np.quantile(scores, 0.90),
                    best=np.max(scores),
                    med_gain=np.median(x[allow, 1]),
                    med_dd=np.median(x[allow, 2]),
                    med_sharpe=np.median(x[allow, 6]),
                    med_add=np.median(x[allow, 9]),
                    med_n=np.median(x[allow, 4]),
                    med_win=np.median(x[allow, 3]),
                    beats=int(m[allow].sum()),
                )
            )
    return q


def execute(t, save=None):
    b = space()
    cols = np.arange(11)
    selection = []
    guard = []
    sensitivity = []
    frontier = []
    ordered = []
    across = np.ones((len(OLD), 2, SIZE), bool)
    started = monotonic()
    cuts = {
        "rooms": np.unique(b[:, 9]),
        "risk": np.unique(b[:, 8]),
        "test": np.unique(b[:, 13]),
        "gate": np.unique(b[:, 7]),
    }
    index = {}
    joint = np.full(SIZE, np.inf)
    for window, (start, end) in PERIODS.items():
        lo, hi = t.day.searchsorted([start, end or 20990101])
        needed = ceil(8 * (hi - lo) / 242)
        valid = np.ones(SIZE, bool)
        score = np.full(SIZE, np.inf)
        observed = {}
        wins = np.ones((len(OLD), 2, SIZE), bool)
        step = None
        for m, scene in enumerate(STRESS):
            x = grid(t, b, lo, hi, m, cols)
            if m == 0:
                main = x
                step = np.zeros(SIZE, bool)
            ref = sim(t, D2, start, scene, end, keep=False)
            np.testing.assert_allclose(
                x[pack(D2)], list(ref.values())[: len(cols)], atol=1e-12
            )
            # 稀疏候选不参选，但邻域仍如实使用它的分数。
            valid &= x[:, 4] >= needed
            score = np.minimum(score, x[:, 0] - ref["score"])
            observed[scene] = x
            for k, key in enumerate(OLD):
                d = sim(t, REF[key], start, scene, end, keep=False)
                ok = (
                    (x[:, 1] > d["gain"] + 1e-9)
                    & (x[:, 2] < d["dd"] - 1.0e-9)
                    & (x[:, 3] >= d["win"] - 1e-9)
                )
                better = ok & (x[:, 6] > d["sharpe"] + 1e-9)
                if key == "D2" and m == 0:
                    step = better
                wins[k, 0] &= ok
                wins[k, 1] &= better
                for label, choose in (("all", True), ("multi", b[:, 9] > 1)):
                    guard.append(
                        dict(
                            window=window,
                            scene=scene,
                            tag=key,
                            family=label,
                            meet=int((ok & choose).sum()),
                            risk=int((better & choose).sum()),
                        )
                    )
        if window in ("Reg", "Full", "Recent"):
            across &= wins
            joint = np.minimum(joint, score)
            for k, key in enumerate(OLD):
                for label, choose in (("all", True), ("multi", b[:, 9] > 1)):
                    guard.append(
                        dict(
                            window=window,
                            scene="joint",
                            tag=key,
                            family=label,
                            meet=int((wins[k, 0] & choose).sum()),
                            risk=int((wins[k, 1] & choose).sum()),
                        )
                    )
        near = smooth(score)
        # Active 在主估价下每年平均至少三笔按已有仓位时发出的额外成交，另留不约束的 Multi。
        groups = dict(
            Single=b[:, 9] == 1,
            Multi=b[:, 9] > 1,
            Active=(b[:, 9] > 1) & (main[:, 9] >= ceil(3 * (hi - lo) / 242)),
            Total=True,
            Risk=True,
            Top=True,
            Point=True,
            MultiPoint=b[:, 9] > 1,
            MultiRisk=b[:, 9] > 1,
            MultiTop=b[:, 9] > 1,
        )
        if window == "Reg":
            groups.update(
                Three=b[:, 9] == 3,
                Four=b[:, 9] == 4,
                DD62=(b[:, 9] > 1) & (main[:, 2] <= 0.0625),
                Core=(b[:, 9] > 1) & (b[:, 7] == 0),
            )
            filters = {
                key: [(k, b[:, col] == k) for k in cuts[key]]
                for col, key in [(9, "rooms"), (8, "risk"), (13, "test"), (7, "gate")]
            }
            sensitivity.extend(summaries(score, filters, main, step))
        for label, cond in groups.items():
            criteria = (
                main[:, 6]
                if label.endswith("Risk")
                else main[:, 1]
                if label.endswith("Top")
                else score
                if label.endswith("Point")
                else near
            )
            ix = int(np.argmax(np.where(valid & cond, criteria, -np.inf)))
            assert (
                valid[ix]
                and np.asarray(cond if isinstance(cond, np.ndarray) else [cond]).any()
            )
            np.testing.assert_allclose(
                near[ix], score[list(adj(ix))].mean(), atol=1e-12
            )
            index[window, label] = ix
            r = unpack(ix)
            for m, scene in enumerate(STRESS):
                d = sim(t, r, start, scene, end, keep=False)
                np.testing.assert_allclose(
                    observed[scene][ix], list(d.values())[: len(cols)], atol=1e-12
                )
                selection.append(
                    dict(
                        window=window,
                        start=start,
                        stop=end,
                        label=label,
                        id=ix,
                        scene=scene,
                        **r.human(),
                        robust=score[ix],
                        local=near[ix],
                        **d,
                    )
                )
        if window in ("Reg", "Full", "Recent"):
            for label, choose in (("all", True), ("multi", b[:, 9] > 1)):
                for maxdd in (0.05, 0.06, 0.0675, 0.075, 0.1, 0.125, 0.20, 1):
                    ok = (main[:, 2] <= maxdd) & valid & choose
                    if not ok.any():
                        continue
                    for kind, col in [("gain", 1), ("sharpe", 6), ("robust", None)]:
                        v = int(
                            np.argmax(
                                np.where(
                                    ok, near if col is None else main[:, col], -np.inf
                                )
                            )
                        )
                        frontier.append(
                            dict(
                                window=window,
                                family=label,
                                dd_limit=maxdd,
                                by=kind,
                                id=v,
                                **unpack(v).human(),
                                **dict(zip(FIELDS[: len(cols)], main[v], strict=True)),
                                robust=score[v],
                                local=near[v],
                            )
                        )
        if window == "Reg":
            # 每一个非报价组合都保留其局部最优，以便审计结构选择。
            z = np.where(valid, near, -np.inf).reshape(NA, NQ)
            for v in np.argmax(z, axis=1) + np.arange(NA) * NQ:
                ordered.append(
                    dict(
                        id=v,
                        **unpack(v).human(),
                        **dict(zip(FIELDS[: len(cols)], main[v], strict=True)),
                        robust=score[v],
                        local=near[v],
                    )
                )
        if save is not None:
            save(window, observed, near, score)
        print(
            window,
            round(monotonic() - started, 1),
            index[window, "Single"],
            index[window, "Multi"],
            flush=True,
        )
        del main, observed, x
    for k, key in enumerate(OLD):
        for label, choose in (("all", True), ("multi", b[:, 9] > 1)):
            guard.append(
                dict(
                    window="Across",
                    scene="joint",
                    tag=key,
                    family=label,
                    meet=int((across[k, 0] & choose).sum()),
                    risk=int((across[k, 1] & choose).sum()),
                )
            )
    # 仅用于三起点事后稳健性，不读入滚动选择。
    z = smooth(joint)
    for label, mask in (("Single", b[:, 9] == 1), ("Multi", b[:, 9] > 1)):
        index["Across", label] = int(np.argmax(np.where(mask, z, -np.inf)))
    data = dict(
        selection=pd.DataFrame(selection),
        dominance=pd.DataFrame(guard),
        sensitivity=pd.DataFrame(sensitivity),
        frontier=pd.DataFrame(frontier),
        methods=pd.DataFrame(ordered),
    )
    return data, index


def select(index):
    q = {
        k: unpack(index["Reg", k])
        for k in [
            "Single",
            "Multi",
            "Active",
            "Point",
            "MultiRisk",
            "Top",
            "Three",
            "Four",
            "Core",
            "Risk",
            "DD62",
            "MultiTop",
        ]
    }
    q["FourPick"] = q.pop("Four")
    for label in ("Single", "Multi", "Active", "Total"):
        q["Walk" + label] = {
            s: unpack(index[before, label])
            for s, before in zip(
                [G, 20250101, 20260101], ["Pre", "Post24", "Post25"], strict=True
            )
        }
    for label in ("Single", "Multi"):
        q["Across" + label] = unpack(index["Across", label])
    return q
