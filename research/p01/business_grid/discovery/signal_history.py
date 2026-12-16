"""每次合资格提案都可以用于以后的观察，历史重叠只用于计算特征。"""

import argparse
from time import perf_counter
import numpy as np
from numba import njit, prange
import pandas as pd
from . import (
    catalog_source as cs,
    consensus,
    nested,
    relearn as rl,
    shape_book as sb,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = rl.DIR / "observations"
WINDOWS = (480, 120, 240, 360, 720, 960, 0)
GATES = ((7, 4), (0, 0), (4, 3), (6, 4), (8, 5), (10, 6), (12, 7), (8, 4), (8, 6))
STATS = (
    "fills",
    "closed",
    "wins",
    "g",
    "loss2",
    "limited",
    "pnl",
    "down",
    "worst",
    "sigma2",
)
SEED = 202612160606


def original(early):
    z = rl.raw(early)
    stage = rl.STAGES[int(not early)]
    t = sb.load(stage, feature=None)
    q = cs.load(cs.DIR / stage)
    q.sold = t.sales
    positions = cs.plans(q, z.book)
    for i, (p, s) in enumerate(positions):
        require(np.array_equal(p, z.view[3][i][0]), "观察首选变化")
        if not early:
            require(np.array_equal(s, z.view[3][i][1]), "近期退出不符")
    ans = rl.Data((*z.view[:3], positions, t.opening, t.mark), z.book, z.codes)
    rl.validate(ans)
    return ans


def observations(x):
    # 统一为信号日下标。第一天只有信号，无买入。
    out = []
    for p, sold in x.view[3]:
        n = p.shape[1]
        ok = sold >= 0
        ratio = np.ones_like(p, dtype=float)
        price = np.zeros_like(ratio)
        a, t = np.where(ok)
        j = p[a, t]
        cost = x.prices[2][t + 1, j]
        price[a, t] = cost
        exit_day = sold[a, t]
        closed = exit_day < n
        ii, jj, kk, h = a[closed], t[closed], j[closed], exit_day[closed]
        ratio[ii, jj] = x.prices[2][h, kk] / price[ii, jj]
        require(
            (exit_day >= t + 2).all()
            and (cost > 0).all()
            and np.isfinite(ratio).all()
            and (ratio >= 0).all(),
            "成交记录异常",
        )
        out.append((p, sold, price, ratio))
    return out


def dates(days, prior, kind):
    pts = consensus.calendar(days, kind, warmed=True)
    if prior:
        pts = np.r_[0, pts]
    obs = np.where(pts == 0, prior - 1, prior + pts)
    return pts.astype(np.int32), obs.astype(np.int32)


@njit(cache=True, parallel=True)
def measure(p, sold, price, ratio, mark, offset, ends, widths):
    # 截点 end 是最后一个已知的收盘日。仅遍历在当日开盘及以前有资格成交的信号。
    out = np.zeros((len(ends), len(widths), len(p), 10))
    for i in prange(len(p)):
        for cut in range(len(ends)):
            last = min(ends[cut] - offset, p.shape[1] - 1)
            if last < 1:
                continue
            for k in range(len(widths)):
                lo = max(0, ends[cut] - offset - widths[k] + 1) if widths[k] else 0
                if lo >= last:
                    continue
                a = out[cut, k, i]
                for t in range(lo, last):
                    u = sold[i, t]
                    if u < 0:
                        continue
                    a[0] += 1
                    if u <= last:
                        x = ratio[i, t]
                        a[1] += 1
                        a[2] += int(x > 1 + 1e-12)
                    else:
                        x = mark[last, p[i, t]] / price[i, t]
                    dx = x - 1.0
                    limited = min(1.2, max(0.8, x))
                    g = np.log(max(1e-6, x))
                    a[3] += g
                    a[4] += min(0.0, dx) ** 2
                    a[5] += np.log(limited)
                    a[6] += dx
                    a[7] += min(0.0, dx)
                    a[8] = min(a[8], dx)
                    a[9] += dx**2
    return out


@njit(cache=True, parallel=True)
def last_results(sold, ratio, options):
    # 同日有多项平仓时按原信号时间先后。仅用前一交易日及更早平仓信息。
    n, m = sold.shape
    out = np.ones((len(options), n, m), np.bool_)
    for i in prange(n):
        clock = np.zeros(m + 1, np.int32)
        for t in range(m):
            if 0 <= sold[i, t] < m:
                clock[sold[i, t] + 1] += 1
        for t in range(m):
            clock[t + 1] += clock[t]
        cursors = clock.copy()
        wins = np.zeros(m + 1, np.int32)
        for t in range(m):
            u = sold[i, t]
            if u >= 0 and u < m:
                cursors[u] += 1
                wins[cursors[u]] = int(ratio[i, t] > 1 + 1e-12)
        for t in range(m):
            wins[t + 1] += wins[t]
        for k in range(len(options)):
            width, limit = options[k]
            if width == 0:
                continue
            for t in range(m):
                count = clock[t]
                if count >= width:
                    out[k, i, t] = wins[count] - wins[count - width] >= limit
    return out


def checked(x, observed, indicator, features, sizes):
    rng = np.random.default_rng(SEED)
    n = len(x.days)
    m = len(x.book)
    for j, (p, s, price, ratio) in enumerate(observed):
        for _ in range(90):
            i = int(rng.integers(0, m))
            c = int(rng.integers(0, len(sizes)))
            t = int(sizes[c])
            k = int(rng.integers(len(WINDOWS)))
            width = WINDOWS[k]
            sell = s[i, :t]
            ok = sell >= 0
            if width:
                ok &= np.arange(t) > t - width
            q = np.flatnonzero(ok)
            d = s[i, q]
            actual = d <= t
            value = np.where(
                actual, x.prices[2][np.minimum(t, d), p[i, q]], x.prices[-1][t, p[i, q]]
            )
            ret = value / x.prices[2][q + 1, p[i, q]]
            dx = ret - 1
            z = [
                len(q),
                int(actual.sum()),
                int((ret[actual] > 1 + 1e-12).sum()),
                np.log(np.clip(ret, 1e-6, None)).sum(),
                np.sum(np.minimum(dx, 0) ** 2),
                np.log(np.clip(ret, 0.8, 1.2)).sum(),
                dx.sum(),
                np.minimum(dx, 0).sum(),
                np.min(dx, initial=0),
                np.sum(dx**2),
            ]
            require(
                np.allclose(z, features[c, k, j, i], atol=1e-10, rtol=1e-10),
                "独立观察重算差异",
            )
            if j != 1:
                continue
            h = int(rng.integers(1, n))
            g = int(rng.integers(len(GATES)))
            past = np.flatnonzero((s[i] >= 0) & (s[i] < h))
            past = past[np.argsort(s[i, past], kind="stable")]
            span, wanted = GATES[g]
            good = (
                span == 0
                or len(past) < span
                or (ratio[i, past[-span:]] > 1 + 1e-12).sum() >= wanted
            )
            require(bool(indicator[g, i, h]) == good, "前日胜负时点错误")


def build(left, right):
    a, b = left, right
    require(a.days[-1] < b.days[0] and a.book.equals(b.book), "观察清单变化")
    window = np.asarray(WINDOWS, np.int32)
    opts = np.asarray(GATES, np.int32)
    f, g = observations(a), observations(b)
    n = len(a.days)
    t1, c1 = dates(a.days, 0, "每月")
    t2, c2 = dates(b.days, n, "每月")
    cuts = np.r_[c1, c2]
    risk = [measure(*v, a.prices[-1], 0, cuts, window) for v in f]
    old = np.stack(risk, axis=2)
    del risk
    add = np.stack([measure(*v, b.prices[-1], n, c2, window) for v in g], axis=2)
    s = old[len(c1) :]
    worst = np.minimum(s[..., 8], add[..., 8])
    new = s + add
    new[..., 8] = worst
    signals = []
    for k, rows in enumerate((f, g)):
        sell, ratio = rows[1][1], rows[1][-1]
        if k:
            # 两段的信号日列相接，早期尚未卖出的交易仅用于盯市。
            prior = np.where(f[1][1] >= n, -1, f[1][1])
            sell = np.column_stack([prior, np.where(sell >= 0, sell + n, -1)]).astype(
                np.int32
            )
            ratio = np.column_stack([f[1][-1], ratio])
        flags = last_results(sell, ratio, opts)
        signals.append(flags[:, :, n:] if k else flags)
    checked(a, f, signals[0], old[: len(c1)], c1)
    local = last_results(g[1][1], g[1][-1], opts)
    checked(b, g, local, add[1:], c2[1:] - n)
    require(np.isfinite(new).all() and np.isfinite(old).all(), "特征含空值")
    return (old[: len(c1)], signals[0], t1, c1), (new, signals[1], t2, c2)


def save(left, right, target):
    start = perf_counter()
    frames = build(left, right)
    files = []
    table(target / "experts.csv", left.book)
    files.append("experts.csv")
    periods = []
    for k, (item, frame) in enumerate(zip((left, right), frames, strict=True)):
        z, active, pts, cuts = frame
        stage = rl.STAGES[k]
        labels = np.r_[left.days, right.days][cuts]
        require((labels <= item.days[pts]).all(), "观察时间越界")
        for d, w in zip(item.days[pts], labels, strict=True):
            periods.append(dict(stage=stage, decision=d, observed=w))
        np.savez_compressed(
            target / (stage + ".npz"),
            metrics=z,
            gates=active,
            points=pts,
            cutoffs=labels,
            days=item.days,
            windows=WINDOWS,
            options=GATES,
        )
        files.append(stage + ".npz")
        print(stage, z.shape, round(perf_counter() - start, 2), flush=True)
    table(target / "cutoffs.csv", pd.DataFrame(periods))
    files.append("cutoffs.csv")
    dump(
        target / "audit.json",
        dict(
            source=digest(__file__),
            measures=list(STATS),
            files={f: digest(target / f) for f in files},
        ),
    )


def load(stage, root=None):
    src = root or DIR / "primary"
    with np.load(nested.read(src, stage + ".npz")) as f:
        require(
            np.array_equal(f["windows"], WINDOWS)
            and np.array_equal(f["options"], GATES),
            "观察版本有变",
        )
        return {v: f[v] for v in f.files}


def main():
    cli = argparse.ArgumentParser()
    cli.parse_args()
    init()
    save(original(True), original(False), DIR / "primary")


if __name__ == "__main__":
    main()
