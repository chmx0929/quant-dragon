"""对候选的成交压力和小扰动排名。这里的所有读数都参与探索，须另留时间顺序、失约、依赖度等反证。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import qmc

from research.rotation_v4_20261220 import credible

from . import account as e
from . import decisions, inputs, score, screen, storage
from . import rules as r

S = screen.S
W = screen.W
BATCH = 640
SEED = 284001
GROUPS = ("duration", "broad", "components", "combine")
FIELDS = [
    "gain",
    "dd",
    "win",
    "n",
    "sharpe",
    "vol",
    "top1",
    "top3",
    "extended",
    "split_sales",
]


def tests(X, U, large=False):
    """每个点使用完全相同的一批偏移，包括向下和向上的非整数档。"""
    reps = len(U)
    A = np.repeat(X, reps, axis=0)

    def move(idx, step, lo=0, hi=999, skip=False):
        delta = np.floor((step * 2 + 1) * U[:, idx]).astype(np.int32) - step
        col = A[:, idx]
        changed = np.clip(col + np.tile(delta, len(X)), lo, hi)
        if skip:
            changed[col == 0] = 0
        A[:, idx] = changed

    for z in [0, S]:
        for k in (1, 2, 6):
            move(z + k, 10 if large else 5)
        move(z + 11, 15 if large else 8, -100, 100)
        move(z + 12, 15 if large else 8, -100, 100)
        move(z + 14, 10 if large else 5, 1, 80)
        move(z + 16, 50 if large else 20, 0, 500, True)
        if large:
            for k in (3, 4, 5, 7, 13):
                move(z + k, 1, int(k in (3, 4)), skip=k > 4)
            move(z + 25, 10, 40, 125)
    move(S + 19, 10 if large else 5, 1, 99)
    if large:
        for j in [20, 21, 22]:
            move(S + j, 1, 2 if j == 21 else 1)
        A[:, S + 22] = np.minimum(A[:, S + 22], A[:, S + 21] - 1)
    move(W, 3 if large else 1, 1, 20)
    A[:, W] = np.where(np.repeat(X[:, W] > 20, reps), np.repeat(X[:, W], reps), A[:, W])
    move(W + 1, 10 if large else 5, -45, 45)
    move(W + 2, 15 if large else 5, 0, 100)
    move(W + 5, 7 if large else 3, 5, 95)
    move(W + 6, 10 if large else 5, -60, 60)
    return A


def sample(X, data, U, large=False):
    out = []
    for j in range(0, len(X), BATCH):
        subset = X[j : j + BATCH]
        A = tests(subset, U, large)
        x, y = score.duo(data, A)

        def view(z):
            return z.reshape(len(subset), len(U))

        out.append(
            pd.DataFrame(
                dict(
                    avg=view(score.points(x, y)).mean(axis=1),
                    low=np.quantile(view(score.points(x, y)), 0.1, axis=1),
                    reg=np.median(view(x[:, 0]), axis=1),
                    auc=np.median(view(y[:, 0]), axis=1),
                    reg_dd=np.quantile(view(x[:, 1]), 0.9, axis=1),
                    auc_dd=np.quantile(view(y[:, 1]), 0.9, axis=1),
                    reg_sr=np.median(view(x[:, 4]), axis=1),
                    auc_sr=np.median(view(y[:, 4]), axis=1),
                    vs45=np.mean(view(score.points(x, y)) > 1.36064, axis=1),
                )
            )
        )
    return pd.concat(out, ignore_index=True)


def pool(groups):
    records = []
    for k in groups:
        g = storage.get(k, "settings")
        records.append(g.assign(section=k))
    df = pd.concat(records, ignore_index=True)
    df = df.drop_duplicates(subset=r.COLUMNS).reset_index(drop=True)
    return df


def frames(src, z):
    A = z[r.COLUMNS].to_numpy(np.int32)
    s = []
    for label, mode in (
        ("normal", "matched"),
        ("joint", "joint_late"),
        ("hard", "hard"),
        ("cent", "onecent"),
    ):
        x, y = score.duo(src, A, mode)
        if mode == "matched":
            np.testing.assert_allclose(z.score, score.points(x, y), rtol=0, atol=1e-9)
        s.append(pd.DataFrame({label: score.points(x, y)}))
        for prefix, sx in (("reg", x), ("auc", y)):
            if mode != "matched":
                s.append(
                    pd.DataFrame(sx, columns=e.NAMES)[FIELDS].add_prefix(
                        label + "_" + prefix + "_"
                    )
                )
    start = e.many(src, A, inputs.DIRECT, "strictOpen")
    s.append(pd.DataFrame(start, columns=e.NAMES)[FIELDS].add_prefix("open_"))
    s.append(pd.DataFrame({"open_score": score.value(start, 456)}))
    return pd.concat(s, axis=1)


def rate(z):
    """混合分是供回看候选排序的偏好，不等于胜率。"""
    z["viable"] = (
        (z.reg_n >= 44)
        & (z.auc_n >= 21)
        & (z.auc_extended >= 3)
        & (z.auc_split_sales >= 3)
        & (z.fund_power > 0)
        & (z.fast_hold != 0)
        & (z.fast_market != 0)
    )
    z["simple"] = (
        (z.fast_arm == 0)
        & (z.slow_arm == 1)
        & (z.fast_price == 0)
        & (z.slow_price == 0)
        & (z.fast_mult == 100)
        & (z.slow_mult == 100)
        & (z.fund_method == 0)
        & (z.fund_market == 1)
        & (z.slow_style == 0)
        & (z.fast_alt < 0)
    )
    z["moderate"] = (
        (z.fund_power <= 35) & (z.fund_center.between(45, 55)) & (z.fund_width >= 20)
    )
    z["clean"] = z.slow_method != 1
    z["robust"] = (
        0.2 * z.score
        + 0.15 * z.joint
        + 0.1 * z.hard
        + 0.05 * z.cent
        + 0.05 * z.open_score
        + 0.2 * z.small_avg
        + 0.1 * z.small_low
        + 0.1 * z.large_avg
        + 0.05 * z.large_low
    )
    z["robust"] -= 0.5 * np.maximum(z.auc_top3 - 0.38, 0) + 0.3 * np.maximum(
        z.reg_top3 - 0.3, 0
    )
    z["robust"] -= 0.25 * np.maximum(z.small_reg_dd - 0.09, 0) + 0.25 * np.maximum(
        z.small_auc_dd - 0.06, 0
    )
    z["median"] = 0.5 * z.small_avg + 0.25 * z.small_low + 0.25 * z.large_avg
    return z


def run(data):
    inputs.check()
    src = decisions.prepare(credible.strict(data))
    z = pool(GROUPS)
    z = z.sort_values("score", ascending=False, kind="stable").reset_index(drop=True)
    v = z[(z.auc_n >= 19) & (z.reg_n >= 40) & (z.fast_extra > 0)]
    # 每类单独留代表，不让总榜掩盖与原始快慢仓差别很大的方案。
    bands = v.family.str.split("_").str[0]
    keep = np.unique(
        np.r_[v.index[:4500], v.groupby([v.section, bands]).head(120).index]
    )
    x = z.iloc[keep].reset_index(drop=True)
    print("候选", len(z), len(x), flush=True)
    A = x[r.COLUMNS].to_numpy(np.int32)
    views = [x, frames(src, x)]
    for label, p in [("small", 7), ("large", 6)]:
        points = qmc.Sobol(r.DIM, seed=SEED + p).random_base2(p)
        views.append(sample(A, src, points, label == "large").add_prefix(label + "_"))
        print("扰动", label, len(x) * len(points), flush=True)
    g = rate(pd.concat(views, axis=1))
    out = []
    for name, mask in dict(
        all=g.viable,
        simple=g.simple,
        clean=g.clean,
        mod=g.moderate,
        low=g.moderate & g.simple,
        own=g.simple & g.clean,
        flow=(g.fund_width >= 20) & g.simple,
        solid=g.simple
        & (g.fund_width >= 20)
        & (g.fund_power <= 40)
        & (g.fund_center == 50),
        balanced=g.small_auc_dd.le(0.06) & g.small_reg_dd.le(0.08),
        strong=g.joint_auc_gain.ge(2.4),
    ).items():
        subset = g[g.viable & mask]
        for by in [
            "score",
            "robust",
            "median",
            "reg_gain",
            "auc_gain",
            "auc_sharpe",
            "reg_sharpe",
        ]:
            if len(subset):
                h = subset.sort_values(by, ascending=False, kind="stable")
                out.append(
                    dict(
                        group=name,
                        by=by,
                        count=len(h),
                        row=h.index[0],
                        best=h.iloc[0][by],
                    )
                )
    return dict(
        compare=g,
        leaders=pd.DataFrame(out),
        pool=pd.DataFrame([dict(n=len(z), sample=len(g), small=128, large=64)]),
    )
