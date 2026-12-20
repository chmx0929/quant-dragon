"""第二轮。只在 v4 原始信号上调整预算或报价，全部结果按事后探索报告。"""

from __future__ import annotations
from itertools import product
import json
import numpy as np
import pandas as pd
from .development import score, js
from .engine import grid, SID, CAP
from .panel import CACHE
from .validation import read_lock, persist
from .refine import spec, rule
from .switching import LabBook
from .inputs import load

# 起止均含当天。前六个相互重叠，不能视作独立样本。
INTERVALS = {
    "all": (20170101, 20261231),
    "main": (20200101, 20261231),
    "since22": (20220101, 20261231),
    "since24": (20240101, 20261231),
    "direct": (20250116, 20261231),
    "dev": (20170101, 20231231),
    "old": (20170101, 20191231),
    "mid": (20200101, 20211231),
    "next": (20220101, 20231231),
    "2024": (20240101, 20241231),
    "2025": (20250101, 20251231),
    "2026": (20260101, 20261231),
}


class Recheck(LabBook):
    def __init__(self, x):
        super().__init__(x)
        self.extra = {}
        enabled = np.flatnonzero(self.base[:, SID])
        # 对每个已选定的首名，只索引到信号日，绝不使用尚未发生的成交。
        rel = np.abs(self.base[enabled, SID].astype(int))
        t, j = x.bars.index[rel].T
        assert np.array_equal(x.bars.sessions[t], x.days[enabled])

        def post(key, dates, vals, cuts):
            y = np.full(self.n, np.nan)
            y[dates] = vals
            self.values[key] = y
            self.extra[key] = cuts

        for k in (1, 5, 10, 20):
            use = t >= k
            q = x.bars.values[t[use, None] + np.arange(-k, 1), j[use, None]]
            with np.errstate(invalid="ignore", divide="ignore"):
                v = q[:, 1:]
                size = (v[:, :, 2] - v[:, :, 3]) / v[:, :, 0] * 100
                gap = (v[:, :, 1] / v[:, :, 0] - 1) * 100
                moves = (q[:, 1:, 8] / q[:, :-1, 8] - 1) * 100
                deals = enabled[use]
                post(f"swing{k}", deals, size.mean(axis=1), (2, 3, 4, 5, 6, 7, 8, 9))
                post(
                    f"opening{k}",
                    deals,
                    gap.mean(axis=1),
                    (-1.0, -0.5, -0.25, 0, 0.25, 0.5, 1.0),
                )
                if k > 1:
                    post(
                        f"sigma{k}",
                        deals,
                        moves.std(axis=1),
                        (1, 1.5, 2, 2.5, 3, 3.5, 4, 5),
                    )
                    post(f"jumps{k}", deals, (moves > 3).sum(axis=1), (1, 2, 3, 4, 5))
                    post(
                        f"red{k}",
                        deals,
                        (moves > 0).mean(axis=1),
                        (0.3, 0.4, 0.5, 0.6, 0.7, 0.8),
                    )
                    post(
                        f"dip{k}",
                        deals,
                        100 * (1 - q[:, -1, 8] / q[:, :, 8].max(axis=1)),
                        (0.5, 1.0, 2.0, 3.0, 5.0),
                    )
        self.level_set = {**self.levels, **self.new, **self.stock_levels, **self.extra}
        for v in (1, 3, 5, 10, 20):
            self.level_set[f"chg_score{v}"] = (-0.10, 0, 0.10, 0.20, 0.30)
        # T 日可知的近期行情特征。官方市场成交额比与主动交易主板总额分开记录。
        for signal, z in [
            ("gate", self.gated),
            ("leader", self.bull & self.gateA),
            ("news", self.base[:, SID] != 0),
            ("above", self.bull),
        ]:
            for n in (10, 20, 60):
                k = f"{signal}_freq{n}"
                self.values[k] = pd.Series(z).rolling(n).mean().to_numpy()
                self.level_set[k] = (
                    0.05,
                    0.1,
                    0.15,
                    0.2,
                    0.25,
                    0.3,
                    0.4,
                    0.5,
                    0.6,
                    0.7,
                )
        for k in self.extra:
            self.values[k][~np.isfinite(self.values[k])] = np.nan

    def plan(self, s):
        p = super().plan(s)
        if "slope" in s:
            side, key, scale, addition = s["slope"]
            apply = (p[:, SID] != 0) & np.isfinite(self.values[key])
            if side != "all":
                apply &= p[:, SID] > 0 if side == "a" else p[:, SID] < 0
            cap = np.rint(scale * self.values[key][apply])
            # 折让都由当日已知百分比决定，单位为基点。下限保证不会追高报价。
            prior = p[apply, CAP] if addition else 0
            p[apply, CAP] = np.clip(prior - cap, -250, 0)
        return p


def full_book(early=False):
    read_lock()
    x = load(early)
    return Recheck(x.section(20110101) if early else x)


def sequence(b):
    yield "base", {}
    for leg in ("a", "b", "all"):
        for k in (
            "swing1",
            "swing5",
            "swing10",
            "swing20",
            "sigma5",
            "sigma10",
            "sigma20",
        ):
            for add in (False, True):
                for scale in (2, 4, 6, 8, 10, 12, 15, 20, 25, 30):
                    yield f"slope-{leg}-{k}-{add}", {"slope": [leg, k, scale, add]}
        for v in range(0, 201, 10):
            yield "flat-" + leg, spec(rule("cap", -v, None, leg))
        for v in range(3, 25):
            yield "memory-" + leg, spec(rule("memory", v, None, leg))
    # 每个条件的切点按升序排列，后续统一考察邻近切点的结果。
    for k, cuts in b.level_set.items():
        for side, direction in product(("a", "b", "all"), (1, -1)):
            actions = [
                ("cut", 0.25),
                ("thin", 0.5),
                ("cheaper", 25),
                ("cheaper", 50),
                ("cheaper", 100),
            ]
            if side == "a":
                actions.extend([("cap", -25), ("cap", 0)])
            for op, val in actions:
                key = f"{side}-{direction}-{k}-{op}-{val}"
                for c in cuts:
                    yield key, spec(rule(op, val, [k, c, direction], side))


def batch(b, plans, windows=None, modes=(0, 1), chunk=384):
    if windows is None:
        windows = INTERVALS
    st = b.x.days.searchsorted([k[0] for k in windows.values()])
    en = b.x.days.searchsorted([k[1] + 1 for k in windows.values()])
    assert np.all(st < en)
    out = np.zeros((len(plans), len(st), len(modes), 8))
    for i in range(0, len(plans), chunk):
        mats = np.stack([b.plan(s) for s in plans[i : i + chunk]])
        v = grid(b.x.days, b.x.bars, mats, st, en, np.asarray(modes))
        assert np.isfinite(v).all() and np.min(v[..., 0]) > 0
        out[i : i + len(v)] = v
    return out, en - st


def summary(labels, plans, stats, length):
    quality = score(stats, length)
    diff = quality - quality[0]
    log = np.log(stats[..., 0] / stats[:1, ..., 0])
    table = pd.DataFrame({"i": np.arange(len(plans)), "family": labels})
    for j, name in enumerate(INTERVALS):
        table[name] = diff[:, j, :].mean(axis=1)
        table["g_" + name] = log[:, j, :].mean(axis=1)
    for q, k in [(0, "long"), (1, "main"), (3, "test"), (4, "clean")]:
        for h, w in [(0, ""), (1, "d")]:
            for i, key in enumerate(("nav", "dd", "n", "win")):
                table[f"{k}_{w}{key}"] = (
                    stats[:, q, h, i]
                    if i != 3
                    else stats[:, q, h, i] / np.maximum(1, stats[:, q, h, 2])
                )
    # 兼顾互不重叠的历史段，不因同一组近期盈利出现在多个窗口就重复计入主目标。
    eras = diff[:, 6:, :].mean(axis=2)
    table["n_positive"] = (eras > 1e-10).sum(axis=1)
    table["worst"] = eras.min(axis=1)
    table["best"] = eras.max(axis=1)
    table["floor"] = diff[:, [0, 1, 3, 4, 5]].min(axis=(1, 2))
    table["avg"] = (
        0.25 * diff[:, :2].mean(axis=(1, 2))
        + 0.25 * np.median(eras, axis=1)
        + 0.20 * eras.mean(axis=1)
        + 0.15 * table.worst
        + 0.15 * table.floor
    )
    # 相同动作与指标的两侧相邻阈值。缺侧只保留实际存在的一侧。
    groups = table.groupby("family", sort=False).avg
    left, right = groups.shift(), groups.shift(-1)
    matrix = pd.concat([left, table.avg, right], axis=1)
    table["local"] = matrix.mean(axis=1) * 0.65 + matrix.min(axis=1) * 0.35
    table["steady"] = (table.avg + table.local) / 2
    table["rule"] = [js(s) for s in plans]
    return table


def research():
    b = full_book()
    labels, plans = zip(*sequence(b))
    print("准备", len(plans), len(b.level_set), flush=True)
    stats, length = batch(b, plans)
    frame = summary(labels, plans, stats, length)
    keep = (frame.floor >= -1e-9) & (frame.avg > 0) & (frame.local > 0)
    hits = frame[keep].sort_values("steady", ascending=False)
    print("多期不劣", len(hits), "改善近期", (hits.direct > 0).sum(), flush=True)
    np.savez(CACHE / "second.npz", stats=stats, length=length)
    frame.to_csv(CACHE / "second.csv", index=False)
    top = hits.drop_duplicates(["long_nav", "test_nav", "main_dnav", "clean_nav"])
    persist("second_review", top.head(30))
    print(
        top[
            [
                "i",
                "steady",
                "all",
                "main",
                "since24",
                "direct",
                "dev",
                "n_positive",
                "rule",
            ]
        ]
        .head(7)
        .round(4)
        .to_string(index=False)
    )


def read_second():
    table = pd.read_csv(CACHE / "second.csv", float_precision="round_trip")
    plans = [json.loads(s) for s in table.rule]
    return table, plans


if __name__ == "__main__":
    research()
