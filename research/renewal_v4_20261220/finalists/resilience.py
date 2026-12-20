"""同一批外生的成交、漏单和中断日历。不把模拟重抽比率当预测胜率。"""

from __future__ import annotations

from hashlib import sha256

import numpy as np

from .. import common as c
from . import library as lib

N = 8192
SEED = 4121926
SCENES = (
    "miss05",
    "miss10",
    "miss20",
    "sell10",
    "both10",
    "streak",
    "scattered",
    "coupled",
    "busy",
)
FIELDS = ["gain", "dd", "win", "n", "sharpe", "gross", "top3"]


def disk(name, y, lo):
    """同一交易日对不同方案施加同一故障。前一晚的策略不能知道次日是否异常。"""
    n, m = y.shape
    rng = np.random.default_rng(SEED + lo + SCENES.index(name))

    def flag(p):
        return rng.random((n, m)) < p

    if name.startswith("miss"):
        return {0: (-1, y < int(name[-2:]) / 100)}
    if name == "sell10":
        return {1: (-1, y < 0.10)}
    if name in ("both10", "streak"):
        hit = y < 0.10
        if name == "streak":
            # 两状态，故障期均长 3 天，平稳占比 10%。初始化按平稳分布。
            for i in range(1, m):
                hit[:, i] = y[:, i] < np.where(hit[:, i - 1], 2 / 3, 1 / 27)
        return {0: (-1, hit), 1: (-1, hit)}
    if name == "scattered":
        return {
            0: (-1, y < 0.10),
            1: (-1, flag(0.05)),
            4: (50, flag(0.20)),
            5: (50, flag(0.20)),
            6: (2, flag(0.10)),
        }
    if name == "coupled":
        # 相关故障，10% 当天不能买卖，另 20% 同日半量且不认开盘并要求五根穿价。
        miss = y < 0.10
        part = (y >= 0.10) & (y < 0.30)
        return {
            0: (-1, miss),
            1: (-1, miss),
            4: (50, part),
            5: (50, part),
            6: (2, part),
        }
    assert name == "busy"
    return {
        0: (-1, y < 0.20),
        1: (-1, flag(0.15)),
        4: (50, flag(0.25)),
        5: (50, flag(0.25)),
        6: (2, flag(0.20)),
    }


def events(name, y, lo):
    d = disk(name, y, lo)
    n = len(y)
    sizes = sum(v.sum(axis=1) for x, v in d.values())
    actions = np.zeros((n, int(sizes.max()), 3), np.int32)
    actions[:, :, 0] = -1
    pos = np.zeros(n, np.int32)
    for key, (value, mask) in d.items():
        row, col = np.nonzero(mask)
        count = mask.sum(axis=1)
        start = np.cumsum(count) - count
        index = np.arange(len(row)) + pos[row] - start[row]
        actions[row, index, 0] = col + lo
        actions[row, index, 1] = key
        actions[row, index, 2] = value
        pos += count.astype(np.int32)
    assert np.array_equal(sizes, pos)
    return actions


def note(d, col):
    return {
        col + k: v
        for k, v in zip(
            ("01", "05", "50", "95", "99"),
            np.quantile(d, [0.01, 0.05, 0.5, 0.95, 0.99]),
            strict=True,
        )
    }


def run(data, config):
    src = c.strict(data)
    out = c.collection()
    for b in lib.CUTS:
        panels = list(lib.books(src, config))
        base = {k: c.stats(s, k, p, b) for k, s, p in panels}
        lo = src.lo(b)
        y = np.random.default_rng(SEED + b).random((N, len(src.days) - lo))
        for name in SCENES:
            act = events(name, y, lo)
            out["calendar"].append(
                dict(
                    start=b,
                    name=name,
                    scenarios=N,
                    days=y.shape[1],
                    events=int(np.sum(act[:, :, 0] >= 0)),
                    digest=sha256(act.astype("<i4", copy=False).tobytes()).hexdigest(),
                )
            )
            records = {}
            for k, s, p in panels:
                result = c.shocks(s, k, p, act, start=b)
                z = result[FIELDS].to_numpy()
                assert np.isfinite(z).all()
                # 抽首、尾、最差路径核对并行账和明细账，连同首次半量卖出后剩余的待卖。
                for j in (0, N - 1, z[:, 0].argmin()):
                    shock = c.model(k).faults(s.t)
                    rows = act[j][act[j, :, 0] >= 0]
                    shock[rows[:, 0], rows[:, 1]] = rows[:, 2]
                    np.testing.assert_allclose(
                        c.stats(s, k, p, b, shock=shock)[FIELDS],
                        z[j],
                        atol=1e-9,
                        rtol=0,
                    )
                records[k] = z
                r, dd, win, n, sr, gross, top = z.T
                out["summary"].append(
                    dict(
                        tag=k,
                        start=b,
                        scene=name,
                        paths=N,
                        **note(r, "g"),
                        **note(dd, "dd"),
                        **note(win, "w"),
                        **note(sr, "sh"),
                        worst=r.min(),
                        max_dd=dd.max(),
                        mean=r.mean(),
                        gross_mean=gross.mean(),
                        down=(r < 0).mean(),
                        reduced=(r < base[k].gain - 1e-9).mean(),
                        below=(np.log1p(r) < 0.5 * np.log1p(base[k].gain)).mean(),
                        dd_gt10=(dd > 0.1).mean(),
                        dd_gt20=(dd > 0.2).mean(),
                    )
                )
            for k, z in records.items():
                for ref in lib.BENCH:
                    if ref == k:
                        continue
                    o = records[ref]
                    gap = np.log1p(z[:, 0]) - np.log1p(o[:, 0])
                    out["comparison"].append(
                        dict(
                            tag=k,
                            start=b,
                            scene=name,
                            ref=ref,
                            paths=N,
                            **note(gap, "delta"),
                            g_more=(gap > 1e-9).mean(),
                            dd_less=(z[:, 1] < o[:, 1] - 1e-9).mean(),
                            sr_more=(z[:, 4] > o[:, 4] + 1e-9).mean(),
                            win_more=(z[:, 2] > o[:, 2] + 1e-9).mean(),
                            vs_clean=(z[:, 0] > base[ref].gain + 1e-9).mean(),
                            dd_vs_clean=(z[:, 1] < base[ref].dd - 1e-9).mean(),
                            trio=(
                                (gap > 1e-9)
                                & (z[:, 1] <= o[:, 1] + 1e-9)
                                & (z[:, 2] >= o[:, 2] - 1e-9)
                            ).mean(),
                        )
                    )
            print("日历冲击", b, name, flush=True)
    return c.join(out)
