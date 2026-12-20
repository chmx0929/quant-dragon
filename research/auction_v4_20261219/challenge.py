"""用与原首名不同的单仓路径检验退出和分配机制。只读离线样本，不改生产配置。"""

from __future__ import annotations
from zlib import crc32

import numpy as np
import pandas as pd
from numba import njit, prange

from research.regime_v4_20261219.panel import restore
from research.regime_v4_20261219.inputs import Quotes, QUOTES
from .config import HERE, filehash, STARTS, MODES, table
from .guarded import History, march, BASE, EMPTY
from .single import R25
from .feedback import peer_gains, signal, feedback
from .balance import clipped
from .breadth import high_low, all_atr
from .cohort import collect, HORIZON
from .exposure import scale

PIN = "d98883ab86b9ca3571e68341150ada784410658934604adb7195b16b9aa4838d"
TAGS = ("v4", "R25", "D20half", "hybrid", "reserve", "steady")
FIELDS = ("nav", "dd", "win", "n", "budget", "deferred", "exposed", "vol")
N = 1024
SEED = 26201219


def universe(a, early):
    # 候选组成只读收盘截面，未来行情只在逐日成交和单独结算十二日后的观察值时使用。
    p = restore(early)
    t, j, lead, gate, first = collect(p, a.x)
    t, j, lead, first = [v[gate] for v in (t, j, lead, first)]
    assert (np.diff(t) >= 0).all()
    side = np.array([crc32(str(x).encode("ascii")) % 2 for x in p.codes])[j]
    atr = all_atr(p, t, j)
    mult = 1 + 0.5 * (clipped(atr) - 1)
    ids = np.where(lead, 1, -1) * np.arange(1, len(j) + 1)
    use, col = np.unique(j, return_inverse=True)
    values = np.empty((len(a.days), len(use), len(QUOTES)))
    for k in range(0, len(a.days), 20):
        rows = np.arange(k, min(len(a.days), k + 20))
        values[k : k + 20] = p.bars(rows[:, None], use[None, :])
    mapping = np.vstack([[-1, -1], np.column_stack([t, col.ravel()])])
    quotes = Quotes(values, mapping, a.days)
    m = (~first) & (t + HORIZON < len(a.days))
    future = t[m, None] + np.arange(1, HORIZON + 1)
    gains, _ = peer_gains(p.bars(future, j[m, None]), lead[m], a.days[future], 0)
    scores = []
    for fold in (-1, 0, 1):
        obs = side[m] != fold
        if fold >= 0:
            assert not set(j[m][obs]).intersection(set(j[side == fold]))
        group = high_low(t[m][obs], atr[m][obs], gains[obs])
        z = pd.DataFrame(
            [
                dict(
                    signal=a.days[i],
                    day=a.days[i + HORIZON],
                    count=n,
                    symmetric=h - low,
                )
                for i, n, h, low in group
            ]
        )
        assert (
            np.searchsorted(a.days, z.day) - np.searchsorted(a.days, z.signal) == 12
        ).all()
        if fold < 0:
            r = feedback(a)
            np.testing.assert_array_equal(z.day, r.day)
            np.testing.assert_allclose(z.symmetric, r.symmetric, atol=1e-11)
        z["fold"] = fold
        scores.append(z)
    return t, first, side, ids, mult, quotes, scores


def selected(n, days, t, mask, seed):
    # 每个日期抽取索引的固定随机流。截掉未来日期对过去选择没有影响。
    loc = np.flatnonzero(mask)
    dates, offsets, sizes = np.unique(t[mask], return_index=True, return_counts=True)
    ret = np.full((n, len(days)), -1, dtype=np.int32)
    if n == 1:
        assert np.max(sizes) == 1
        ret[0, dates] = loc
    else:
        rng = np.random.default_rng(seed)
        for d, i, size in zip(dates, offsets, sizes):
            ret[:, d] = loc[i + rng.integers(size, size=n)]
    return ret


@njit(cache=True, parallel=True)
def runs(days, bars, p, cool, calm, at, ids, weights, enabled, rule, lo, mode):
    # 每种报价重新跑账户，不能沿用基准成交列表或它的减仓记录。
    data = np.empty((len(at), len(rule), 8))
    for i in prange(len(at)):
        x = p.copy()
        for k in range(len(rule)):
            for t in range(len(days)):
                ix = at[i, t]
                x[t, 0] = 0
                x[t, 9] = 0
                if ix >= 0:
                    x[t, 0] = ids[ix]
                    on = (enabled[t] and k in (2, 3, 4)) or k == 5
                    w = weights[ix, int(k == 4)] if on else (0.95 if k == 4 else 1.0)
                    x[t, 5] = 0.5 * w
                    x[t, 6] = 0.25 * w
            f = march(days, bars, x, cool, calm, lo, len(days), rule[k], mode, EMPTY)
            n = f[:, 3].sum()
            nav = f[:, 0]
            r = np.empty(len(f))
            r[0] = nav[0] - 1
            r[1:] = nav[1:] / nav[:-1] - 1
            data[i, k, 0] = nav[-1]
            data[i, k, 1] = f[:, 2].max()
            data[i, k, 2] = f[:, 4].sum() / max(n, 1)
            data[i, k, 3] = n
            data[i, k, 4] = f[:, 9].sum() / max(f[:, 7].sum(), 1)
            data[i, k, 5] = f[:, 11].sum()
            data[i, k, 6] = f[:, 6].mean()
            data[i, k, 7] = r.std() * np.sqrt(242.0)
    return data


def report(y, rec):
    base = y[:, 0]
    for i, tag in enumerate(TAGS):
        values = y[:, i]
        versus = [(0, "v4")]
        if tag == "hybrid":
            versus.extend([(1, "R25"), (5, "steady"), (2, "D20half")])
        for idx, against in versus:
            ref = y[:, idx]
            diff = values[:, 0] / ref[:, 0] - 1
            dd = values[:, 1] - ref[:, 1]
            win = values[:, 2] - ref[:, 2]
            vol = values[:, 7] - ref[:, 7]
            yield dict(
                **rec,
                tag=tag,
                against=against,
                paths=len(y),
                **dict(zip(FIELDS, np.median(values, axis=0))),
                base=np.median(base[:, 0]),
                mean_diff=np.mean(diff),
                p10=np.quantile(diff, 0.1),
                relative=np.median(diff),
                p90=np.quantile(diff, 0.9),
                better=np.mean(diff > 1e-10),
                worse=np.mean(diff < -1e-10),
                higher_dd=np.mean(dd > 1e-10),
                dd_delta=np.median(dd),
                win_delta=np.median(win),
                higher_vol=np.mean(vol > 1e-10),
                joint=np.mean((diff > 1e-10) & (dd <= 1e-10) & (win >= -1e-10)),
            )


def experiment(early):
    a = History(early)
    t, first, side, ids, mult, q, scores = universe(a, early)
    weights = np.column_stack([scale(mult), scale(mult * 0.95)])
    starts = STARTS[-1:] if early else STARTS[:-1]
    known = table("single")
    rules = np.asarray([BASE, R25, BASE, R25, R25, R25], float)
    rows = []
    for i, z in enumerate(scores):
        fold = i - 1
        on = signal(a.days, z) > 0
        for kind in ["original", "others"]:
            n = 1 if kind == "original" else N if not i else N // 2
            pool = (
                first
                if kind == "original"
                else (~first) & ((fold < 0) | (side == fold))
            )
            at = selected(n, a.days, t, pool, SEED + 17 * i)
            # 时间前缀复核，重新生成前 2/3 序列，首名与随机路径都必须不变。
            cut = len(a.days) * 2 // 3
            short = selected(n, a.days[:cut], t, pool & (t < cut), SEED + 17 * i)
            np.testing.assert_array_equal(at[:, :cut], short)
            if kind == "original":
                np.testing.assert_array_equal(
                    at[0] >= 0, (a.p[:, 0] != 0) & (a.days >= 20110101)
                )
            for s in starts:
                lo = int(a.days.searchsorted(s))
                coverage = at[:, lo:] >= 0
                active = on[None, lo:] & coverage
                for mode in ("matched", "open"):
                    y = runs(
                        a.days,
                        q,
                        a.p,
                        a.cool,
                        a.calm,
                        at,
                        ids,
                        weights,
                        on,
                        rules,
                        lo,
                        MODES.index(mode),
                    )
                    assert np.isfinite(y).all() and np.min(y[:, :, 0]) > 0
                    if kind == "original" and not i:
                        saved = (
                            known[(known.start == s) & (known["mode"] == mode)]
                            .set_index("tag")
                            .loc[list(TAGS)]
                        )
                        v = saved[["gain", "dd", "win", "n"]].to_numpy()
                        v[:, 0] += 1
                        np.testing.assert_allclose(
                            y[0, :, :4], v, atol=1e-10, rtol=1e-10
                        )
                    rec = dict(
                        start=s,
                        mode=mode,
                        kind=kind,
                        fold=fold,
                        signals=int(coverage[0].sum()),
                        enabled=int(active[0].sum()),
                        groups=len(z),
                    )
                    rows += list(report(y, rec))
    return pd.DataFrame(rows), pd.concat(scores, ignore_index=True)


def evaluate():
    assert __debug__ and filehash(HERE / "CHALLENGE_PLAN.md") == PIN
    pieces = [experiment(k) for k in (False, True)]
    return {
        name: pd.concat(seq, ignore_index=True)
        for name, seq in zip(("trials", "scores"), zip(*pieces))
    }


def canonical(frame):
    return frame.to_csv(index=False, float_format="%.13g", lineterminator="\n")


if __name__ == "__main__":
    for name, data in evaluate().items():
        target = HERE / "challenge" / (name + ".csv")
        if canonical(data) != target.read_text(encoding="utf8"):
            raise ValueError(f"换股检验 {name} 不一致")
        print(name, len(data), "复算一致")
