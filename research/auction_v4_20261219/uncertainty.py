"""对已实现的配对收益做时间块重抽样，并以同一组符号重排整族卖出方案。"""

from itertools import product
import numpy as np
from numba import njit, prange

from .config import grid, states, DIRECT, CUT, MODES, write
from .account import run, EMPTY
from .guarded import History, BASE, TESTS

SEED = 718632


@njit(cache=True, parallel=True)
def monthly(days, bars, p, m, policies, lo, mode, chunk, nb):
    z = np.zeros((len(policies), nb))
    for k in prange(len(policies)):
        a = run(
            days, bars, p, m, policies[k : k + 1], lo, len(days), mode, True, EMPTY
        )[-1]
        prev = 1.0
        for i in range(len(a)):
            z[k, chunk[i]] += np.log(a[i, 0] / prev)
            prev = a[i, 0]
    return z


def logret(f):
    return np.diff(np.log(np.r_[1.0, f[:, 0]]))


def randomization(a, s, mode):
    lo = a.days.searchsorted(s)
    bucket = np.unique(a.days[lo:] // 100, return_inverse=True)[1]
    base = logret(a.run(s, BASE, mode))
    n_months = bucket.max() + 1
    raw = monthly(
        a.days,
        a.x.bars,
        a.p,
        states(a.x),
        grid(),
        lo,
        MODES.index(mode),
        bucket,
        n_months,
    )
    np.testing.assert_allclose(
        raw[0], np.bincount(bucket, weights=base), atol=1e-11, rtol=1e-11
    )
    # 在原卖出网格之外再加入拆单与退出保护。未包括历次研究中的其他尝试，不能据此推断全项目显著性。
    tags = [t for t in TESTS if t != "v4"]
    alt = [np.bincount(bucket, weights=logret(a.run(s, TESTS[t], mode))) for t in tags]
    original = np.vstack([raw[1:], alt]) - raw[0]
    original[np.abs(original) < 1e-11] = 0.0
    rows = []
    for size in (1, 3, 6):
        b = np.add.reduceat(original, np.arange(0, n_months, size), axis=1)
        norm = np.sqrt((b * b).sum(axis=1))
        b = b / np.maximum(norm, 1e-14)[:, None]
        stat = b.sum(axis=1)
        k = b.shape[1]
        if k <= 12:
            permutations = np.asarray(list(product([-1.0, 1.0], repeat=k)))
            add = 0
        else:
            rng = np.random.default_rng(SEED + s + size)
            permutations = rng.choice([-1.0, 1.0], (8192, k))
            add = 1
        largest = []
        singles = []
        for cut in range(0, len(permutations), 160):
            samples = permutations[cut : cut + 160] @ b.T
            largest.append(samples.max(axis=1))
            singles.append(samples[:, -len(tags) :])
        top = np.concatenate(largest)
        one = np.vstack(singles)
        for i, tag in enumerate(tags):
            z = stat[len(stat) - len(tags) + i]
            rows.append(
                dict(
                    start=s,
                    mode=mode,
                    tag=tag,
                    block_months=size,
                    blocks=k,
                    rules=len(b),
                    live=int(np.sum(norm > 1e-11)),
                    observed=z,
                    relative=np.expm1(original[i - len(tags)].sum()),
                    permutations=len(permutations),
                    single=(add + int(np.sum(one[:, i] >= z - 1e-10)))
                    / (len(permutations) + add),
                    maximum=(add + int(np.sum(top >= z - 1e-10)))
                    / (len(permutations) + add),
                )
            )
    return rows


@njit(cache=True)
def replicate(daily, sales, wins, starts, length):
    n = len(daily)
    samples = np.empty((len(starts), 3))
    for i in range(len(starts)):
        payoff = np.zeros(2)
        peak = np.zeros(2)
        dd = np.zeros(2)
        counts = np.zeros(2)
        won = np.zeros(2)
        for j in range(n):
            k = (starts[i, j // length] + j % length) % n
            for s in (0, 1):
                payoff[s] += daily[k, s]
                peak[s] = max(peak[s], payoff[s])
                dd[s] = max(dd[s], peak[s] - payoff[s])
                counts[s] += sales[k, s]
                won[s] += wins[k, s]
        samples[i, 0] = np.expm1(payoff[1] - payoff[0])
        samples[i, 1] = np.exp(-dd[0]) - np.exp(-dd[1])
        samples[i, 2] = (
            won[1] / max(1.0, counts[1]) - won[0] / max(1.0, counts[0])
            if counts.min() > 0
            else np.nan
        )
    return samples


def bootstrap(a, s, mode, tags=("mature", "all_bid")):
    ref = a.run(s, BASE, mode)
    rows = []
    for tag in tags:
        alt = a.run(s, TESTS[tag], mode)
        raw = np.column_stack((logret(ref), logret(alt)))
        sales = np.column_stack((ref[:, 3], alt[:, 3]))
        wins = np.column_stack((ref[:, 4], alt[:, 4]))
        for length in (21, 63, 126):
            rng = np.random.default_rng(SEED + length + s)
            m = len(raw)
            draws = rng.integers(0, m, size=(8192, (m + length - 1) // length))
            z = replicate(raw, sales, wins, draws, length)
            rec = dict(
                tag=tag,
                start=s,
                mode=mode,
                days=length,
                draws=len(z),
                observed=alt[-1, 0] / ref[-1, 0] - 1,
                pos=np.mean(z[:, 0] > 0),
                smaller_dd=np.mean(z[:, 1] < 0),
                all_three=np.mean((z[:, 0] > 0) & (z[:, 1] <= 0) & (z[:, 2] >= 0)),
            )
            for i, col in enumerate(("edge", "drawdown", "win")):
                for key, v in zip(
                    ("lower", "median", "upper"),
                    np.nanquantile(z[:, i], [0.025, 0.5, 0.975]),
                ):
                    rec[f"{col}_{key}"] = v
            rows.append(rec)
    return rows


def main():
    a = History()
    random, confidence = [], []
    for s in (20200101, CUT, DIRECT):
        for mode in ("matched", "open", "miss"):
            if s == DIRECT and mode == "open":
                continue
            if mode != "miss":
                random += randomization(a, s, mode)
            confidence += bootstrap(a, s, mode)
    r = write("multiple", random)
    c = write("intervals", confidence)
    print(
        r[(r.tag == "mature") & (r.block_months == 3)][
            ["start", "mode", "relative", "single", "maximum"]
        ]
        .round(4)
        .to_string(index=False)
    )
    print(
        c[(c.tag == "mature") & (c.days == 63)][
            ["start", "mode", "edge_lower", "edge_upper", "pos", "smaller_dd"]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    main()
