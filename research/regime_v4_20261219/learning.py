"""以已完成的虚拟观察为样本，逐月向前拟合。模型账户与持仓记忆完全分开。"""

from __future__ import annotations
import numpy as np
import pandas as pd
from .refine import ResearchBook, rule, spec, joint
from .engine import run, HOLD, TRAIL, CAP, SID
from .development import evaluate, save_screen, CUTOFF, load, js


def closed_examples(x, leg):
    """每个交易日独立观察原分支首名，取消市场门，维持首名约束及交易限制。

    收集的是监督学习标签。保留从信号到实际平仓的完整时间。模拟价格统一用
    当日不利估价，避免直接竞价有无的年代切换。没有成交、尚未平仓均不入样本。
    """
    assert leg in (0, 1)
    ids = x.ids[:, leg]
    mask = ids > 0
    if leg == 0:
        mask &= x.features[ids, 12] >= 5
    trial = np.zeros((len(ids), 11), float)
    trial[:, 5] = 0.5
    trial[:, 6] = 0.25
    trial[:, HOLD] = 4 if leg else 6
    trial[:, CAP] = 0 if leg else -50
    trial[:, TRAIL] = 3 if leg else 0
    events = []
    for t in np.flatnonzero(mask):
        trial[t, SID] = (-1 if leg else 1) * ids[t]
        # 未平仓则继续逐日观察，直到平仓、失去盯市依据或样本结束。
        track = run(
            x.days, x.bars, trial, t, min(t + 16, len(ids)), 5, 0.0, True, -1, True
        )[-1]
        if track[-1, 6] and t + 16 < len(ids):
            track = run(x.days, x.bars, trial, t, len(ids), 5, 0.0, True, -1, True)[-1]
        sold = np.flatnonzero(track[:, 3])
        if len(sold):
            assert len(sold) == 1 and sold[0] >= 2
            events.append((t, t + sold[0], track[sold[0], 5]))
        trial[t, SID] = 0
    # 平仓时间相同按信号日排序。必须先平仓再进入训练集，至少隔一日。
    e = pd.DataFrame(events, columns=["start", "end", "r"]).sort_values(
        ["end", "start"]
    )
    assert (e.end - e.start >= 2).all()
    return e.reset_index(drop=True)


def features(b, leg):
    """固定尺度并截尾。中心化基于当次训练集，无全样本拟合。"""
    x, m = b.x, b.m
    v = b.values
    stock = x.features[x.ids[:, leg]].astype(float)

    def safe(a):
        return np.nan_to_num(np.clip(np.column_stack(a), -3, 3))

    tape = safe(
        [
            (m.score - 50) / 20,
            (m["count"] - 60) / 40,
            (m.advance - 0.5) / 0.25,
            (m.above20 - 0.5) / 0.25,
            (m.market_vol - 1) / 0.2,
            (m.lock_ratio - 0.65) / 0.15,
            (v["idx_ret20"]) / 6,
            v["idx_vol20"],
            (v["hot5"] - 60) / 40,
            (v["amt_ratio5_60"] - 1) / 0.25,
            v["chg_score3"] / 0.25,
            v["follow5"] / 0.5,
            (v["high_ratio5_60"] - 1) / 0.5,
        ]
    )
    one = safe(
        [
            stock[:, 0] / 5,
            stock[:, 2] / 10,
            stock[:, 4] / 20,
            stock[:, 5] / 4,
            (stock[:, 6] - 0.75) / 0.2,
            np.log1p(stock[:, 7]),
            stock[:, 9] / 3,
            stock[:, 12] / 7,
            stock[:, 14] / 10,
            stock[:, 19] / 5,
            stock[:, 25] / 0.5,
            stock[:, 28] / 3,
            stock[:, 29] / 5,
            stock[:, 30] / 7,
            stock[:, 33],
        ]
    )
    return (tape, one, np.column_stack([tape, one]))


def expanding_scores(b, leg, events):
    x = b.x
    days = x.days
    train_end = events.end.to_numpy(int)
    starts = events.start.to_numpy(int)
    gain = events.r.to_numpy(float)
    y = np.clip(gain / 0.08, -2.0, 2.0)
    mats = features(b, leg)
    # 截至当日的训练样本不足时，仍发布空值，维持原决策。
    scores = {
        f"ridge_{name}_{spans}_{reg}": np.full(len(days), np.nan)
        for spans in (252, 504, 1008)
        for name in ("tape", "stock", "mix")
        for reg in (0.1, 1.0)
    }
    dates = np.flatnonzero(np.r_[True, np.diff(days // 100) != 0])
    for spans in (252, 504, 1008):
        for first, last in zip(dates, np.r_[dates[1:], len(days)]):
            # 月初一次建模。只使用前一交易日或更早结束的样本。
            lo, hi = np.searchsorted(train_end, [first - spans, first])
            if hi - lo < 100 or first < 200:
                continue
            take = starts[lo:hi]
            target = y[lo:hi]
            assert train_end[hi - 1] < first and np.max(take) < first
            for name, mat in zip(("tape", "stock", "mix"), mats):
                X = mat[take]
                center = X.mean(axis=0)
                z = X - center
                sample = mat[first:last] - center
                g = z.T @ z / len(take)
                prod = z.T @ (target - target.mean()) / len(take)
                for reg in (0.1, 1.0):
                    w = np.linalg.solve(g + reg * np.eye(z.shape[1]), prod)
                    ref = np.sort(z @ w)
                    pred = sample @ w
                    key = f"ridge_{name}_{spans}_{reg}"
                    arr = scores[key]
                    arr[first:last] = np.searchsorted(ref, pred, side="right") / len(
                        ref
                    )
    # 今日只有过去已结束样本的总体统计值，不允许读取今日尚未兑现的标签。
    mature = np.searchsorted(train_end, np.arange(len(days)))
    for n in (12, 24, 48, 96):
        for name, arr in [("earn", y), ("won", (gain > 0).astype(float))]:
            st = np.cumsum(np.r_[0.0, arr])
            avg = (st[mature] - st[np.maximum(mature - n, 0)]) / n
            ref = (st[mature] - st[np.maximum(mature - 120, 0)]) / 120
            scores[f"recent_{name}_{n}"] = np.where(mature >= 120, avg - ref, np.nan)
    return scores


class DynamicBook(ResearchBook):
    def __init__(self, x):
        super().__init__(x)
        self.observed = [closed_examples(x, i) for i in (0, 1)]
        a, b = [
            expanding_scores(self, i, events) for i, events in enumerate(self.observed)
        ]
        self.adaptive = {}
        for key in a:
            cut = (
                (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
                if key.startswith("ridge")
                else (-0.15, -0.10, -0.05, 0, 0.05, 0.10, 0.15)
            )
            self.adaptive[key] = cut
            self.values[key] = np.where(self.bull, a[key], b[key])
            self.values["A" + key] = a[key]
            self.values["B" + key] = b[key]
        self.values["vote_model"] = np.mean(
            [
                self.values[f"ridge_{name}_{n}_1.0"]
                for name in ("tape", "stock", "mix")
                for n in (252, 504, 1008)
            ],
            axis=0,
        )
        self.adaptive["vote_model"] = (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8)


def choices(b):
    for key, cuts in b.adaptive.items():
        for side in ("all", "a", "b"):
            for op, val, direction in (
                ("skip", 0, -1),
                ("cut", 0.25, -1),
                ("hold", [8, 6], 1),
                ("hold", [4, 3], -1),
                ("profit", 6, -1),
            ):
                for c in cuts:
                    yield spec(rule(op, val, [key, c, direction], side))
    # 不在旧选股日递补。额外交易只在原市场门关闭时评估。
    for leg in (0, 1):
        for key in ("ridge_mix_504_1.0", "ridge_tape_504_1.0", "ridge_stock_504_1.0"):
            for threshold in (0.7, 0.8, 0.9, 0.95):
                for condition in (
                    ["wide1", 0.25, -1],
                    ["vol10_1", 1.1, 1],
                    ["hot1", 80, 1],
                    ["score1", 70, 1],
                ):
                    yield spec(
                        rule(
                            "secondary",
                            leg,
                            joint(["AB"[leg] + key, threshold, 1], condition),
                        )
                    )


def screen():
    b = DynamicBook(load().section(20170101, CUTOFF))
    print(
        [
            (len(u), round(u.r.mean(), 3), int((u.end - u.start).max()))
            for u in b.observed
        ]
    )
    specs = [{}, *choices(b)]
    stats, sz = evaluate(b, specs)
    d = save_screen("learning", specs, stats, sz)
    top = d[d.eligible & (d.positive >= 2)].sort_values("robust", ascending=False)
    print("通过", len(top), flush=True)
    for r in top.groupby("op", sort=False).head(1).itertuples():
        print(
            r.i,
            js(specs[r.i]),
            np.round([r.robust, r.dev, r.nav, r.dd, r.dnav, r.ddd], 3),
        )


if __name__ == "__main__":
    screen()
