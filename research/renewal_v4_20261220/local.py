"""沿预先记下的笛卡尔网格，把单点与周围的行情、强弱、续期和权重门综合。"""

from __future__ import annotations

from hashlib import sha256
from time import monotonic

import numpy as np
import pandas as pd

from research.rotation_v4_20261220 import credible

from . import account as e
from . import decisions, inputs, score, screen
from . import rules as r

S, W = screen.S, screen.W
# 风格、强弱指标、门槛序列、每晚提高或每级宽度、额外日。
FAMILIES = {
    "M": (5, 6, [5, 10, 15, 20, 25], [-20, -15, -10, -5, 0], [5, 10, 15], [4, 5, 6, 7]),
    "P": (
        4,
        2,
        [10, 20, 30, 40, 50],
        [-30, -20, -10, 0, 10],
        [30, 40, 50],
        [3, 4, 5, 6],
    ),
    "G": (
        9,
        2,
        [30, 40, 50, 60, 70],
        [-50, -40, -30, -20, -10],
        [15, 25, 35],
        [4, 5, 6, 8],
    ),
    "H": (
        1,
        12,
        [-10, 0, 10, 20, 30],
        [-20, -15, -10, -5, 0],
        [20],
        [2, 3, 4, 5, 6, 7],
    ),
}
QUOTES = (
    (50, 20, 50, 10),
    (50, 20, 60, 10),
    (60, 40, 60, 50),
    (60, 50, 60, 50),
    (50, 50, 60, 60),
    (50, 50, 50, 50),
)
STAGES = ((1, 4, 5), (4, 6, 6), (5, 6, 4))
# 前四维和后三维沿有序座标各自平滑。报价及触发不假定相邻编号相似。
TAIL = [
    (50, 67, 75, 80),
    QUOTES,
    STAGES,
    (10, 14, 16, 18, 20),
    (30, 35, 40, 45),
    (0, 10, 20, 30, 40),
]
GROUPS = ("all", "smooth", "own", "original", "same", "balanced")
STEP = 48000


def axes(k):
    return FAMILIES[k][2:] + tuple(TAIL)


def make(k):
    policy = r.C45.change(
        left={"style": FAMILIES[k][0], "hold": FAMILIES[k][1], "market": 7}
    )
    choices = axes(k)
    shape = tuple(map(len, choices))
    ids = np.indices(shape, dtype=np.int8).reshape(len(shape), -1)
    X = np.tile(r.vector(policy), (ids.shape[1], 1))
    for v, idx, cols in zip(
        choices,
        ids,
        [
            [11],
            [12],
            [14],
            [13],
            [S + 19],
            [1, 2, S + 1, S + 2],
            [S + 23, S + 20, S + 21],
            [W],
            [W + 1],
            [W + 2],
        ],
        strict=True,
    ):
        X[:, cols] = np.asarray(v)[idx].reshape(len(X), len(cols))
    return X, shape


def adjust(z, shape):
    view = z.reshape(shape)
    blend = view.copy()
    for j, n in enumerate(shape):
        q = np.arange(n)
        if j in (5, 6):
            continue
        if n > 1:
            along = (
                view.take(np.minimum(q + 1, n - 1), j)
                + view.take(np.maximum(q - 1, 0), j)
            ) * 0.5
            blend += along
        else:
            blend += view
    # 1 份原位、8 份单维邻域。另给原位一部分权重。
    return 0.25 * z + 0.75 * blend.ravel() / 9


def stats(src, X):
    # 一次只取一小批，不把全部压力路径留在内存。
    reg, auc = score.duo(src, X)
    base = score.points(reg, auc)
    j, k = score.duo(src, X, "joint_late")
    hard = score.points(*score.duo(src, X, "hard"))
    one = e.many(src, X, inputs.DIRECT, "strictOpen")
    combined = (
        0.60 * base
        + 0.25 * score.points(j, k)
        + 0.1 * hard
        + 0.05 * score.value(one, 456)
    )
    active = (
        (auc[:, 16] >= 6) & (auc[:, 21] >= 3) & (reg[:, 3] >= 45) & (auc[:, 3] >= 21)
    )
    return pd.DataFrame(
        dict(
            combined=combined,
            score=base,
            active=active,
            reg=reg[:, 0],
            auc=auc[:, 0],
            reg_dd=reg[:, 1],
            auc_dd=auc[:, 1],
            reg_win=reg[:, 2],
            auc_win=auc[:, 2],
            reg_sr=reg[:, 4],
            auc_sr=auc[:, 4],
            reg_top=reg[:, 9],
            auc_top=auc[:, 9],
            joint_reg=j[:, 0],
            joint_auc=k[:, 0],
            joint_sr=k[:, 4],
            open_auc=one[:, 0],
            hard=hard,
            extra=auc[:, 16],
            split=auc[:, 21],
        )
    )


def masks(X):
    classic = X[:, S + 23] == 1
    even = (X[:, W + 2] >= 20) & (X[:, W + 1] <= 40)
    original = np.all(X[:, [1, 2, S + 1, S + 2]] == QUOTES[0], axis=1)
    yield "all", classic
    yield "smooth", classic & even
    yield "own", ~classic
    yield "own_smooth", ~classic & even
    yield "original", classic & original
    yield "original_smooth", classic & original & even
    yield (
        "same",
        classic
        & (X[:, 1] == X[:, 2])
        & (X[:, S + 1] == X[:, 2])
        & (X[:, 2] == X[:, S + 2]),
    )
    yield "balanced", classic & even & (X[:, S + 19] <= 75)
    yield "half", classic & (X[:, S + 19] == 50)


def run(data):
    inputs.check()
    src = decisions.prepare(credible.strict(data))
    out = []
    total = []
    cohort = []
    start = monotonic()
    for label in FAMILIES:
        X, shape = make(label)
        screen.checked(X)
        t = []
        for i in range(0, len(X), STEP):
            t.append(stats(src, X[i : i + STEP]))
            if i % (5 * STEP) == 0:
                print(label, i, len(X), round(monotonic() - start, 1), flush=True)
        z = pd.concat(t, ignore_index=True)
        z["smoothed"] = adjust(z.combined.to_numpy(), shape)
        z["stable"] = (
            z.smoothed
            - 0.25 * np.maximum(0, z.reg_top - 0.3)
            - 0.4 * np.maximum(0, z.auc_top - 0.38)
        )
        z["stable"] -= np.maximum(0, z.reg_dd - 0.07) + np.maximum(0, z.auc_dd - 0.045)
        for group, mask in masks(X):
            sub = z.loc[mask & z.active]
            cohort.append(
                dict(
                    kind=label,
                    group=group,
                    num=len(sub),
                    score=sub.score.max(),
                    stable=sub.stable.max(),
                    reg=sub.reg.median(),
                    auc=sub.auc.median(),
                    reg_dd=sub.reg_dd.median(),
                    auc_dd=sub.auc_dd.median(),
                    reg_sr=sub.reg_sr.median(),
                    auc_sr=sub.auc_sr.median(),
                )
            )
            for by in ("score", "stable", "smoothed", "reg", "auc"):
                if len(sub):
                    best = sub.nlargest(12, by)
                    loc = best.index
                    out.append(
                        pd.concat(
                            [
                                best.assign(
                                    kind=label,
                                    group=group,
                                    by=by,
                                    pos=loc,
                                    rank=np.arange(1, len(best) + 1),
                                ).reset_index(drop=True),
                                pd.DataFrame(X[loc], columns=r.COLUMNS),
                            ],
                            axis=1,
                        )
                    )
        total.append(
            dict(
                kind=label,
                count=len(X),
                active=int(z.active.sum()),
                digest=sha256(X.tobytes()).hexdigest(),
                above=int((z.score > 1.36064).sum()),
                high=z.score.max(),
                reg=z.reg.max(),
                auc=z.auc.max(),
            )
        )
        del X, z, t
    return dict(
        leaders=pd.concat(out, ignore_index=True),
        panel=pd.DataFrame(cohort),
        summary=pd.DataFrame(total),
    )
