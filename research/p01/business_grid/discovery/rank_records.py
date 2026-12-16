"""对当时已知的严格名次方法，分别记录第一、第二名的月度历史。"""

from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange
from . import bank, consensus, period_bank as pb, single_rank as sr, smooth, utility
from .common import init, table, dump, digest
from ..settings import require

DIR = sr.DIR / "records"
LENGTHS = (480, 240, 960, 0)
MINIMA = (4, 1, 8, 12, 16)
LABELS = ("均分", "S", "C", "R", "合并")


def source(early):
    q, order, flags, days = sr.schedules(early)
    strict = q[~q.keep_slot].reset_index(drop=True)
    with pb.assets(early) as b:
        first = max(0, b.stamp("20180101" if early else "20220101") - 1)
        return strict, dict(
            order=order,
            flags=flags,
            days=days[first:],
            args=(b.picks, b.sold, b.opening, b.mark, first, b.size[1]),
        )


def calendar(dates, offset):
    points = consensus.calendar(dates, "每月", warmed=True)
    points = np.unique(np.r_[0, points])
    observed = offset + np.where(points, points + 1, 0)
    return points, observed


@njit(cache=True, parallel=True)
def reverse(nav, count, wins, stop, lengths):
    data = np.zeros((len(nav), len(stop), len(lengths), 4))
    for i in prange(len(nav)):
        for k in range(len(stop)):
            end = stop[k]
            if end <= 0:
                continue
            for u in range(len(lengths)):
                width = lengths[u]
                start = 0 if width == 0 else end - width
                if start < 0:
                    continue
                base = nav[i, start - 1] if start else 1.0
                n = count[i, end - 1] - (count[i, start - 1] if start else 0)
                w = wins[i, end - 1] - (wins[i, start - 1] if start else 0)
                value = nav[i, end - 1]
                dd = 0.0
                low = value
                for t in range(end - 2, start - 1, -1):
                    v = nav[i, t]
                    dd = max(dd, 1 - low / v)
                    low = min(low, v)
                dd = max(dd, 1 - low / base)
                data[i, k, u, 0] = n
                data[i, k, u, 1] = w
                data[i, k, u, 2] = value / base
                data[i, k, u, 3] = dd
    return data


def histories(source, keys, rank):
    route = sr.prepare(keys, source["order"], source["flags"], rank)
    return bank.exposures(route, *source["args"])


def verify(data, history, periods):
    require((history[0] > 0).all(), "须增加清零账户处理")
    for j in (0, 7, 16, 27, 42, 47, 48, 52, 63, 81, 96, len(periods) - 1):
        end = periods[j]
        for k, width in enumerate(LENGTHS):
            if not end or end < width:
                require(np.all(data[:, j, k] == 0), "早期记录有回填")
                continue
            start = 0 if not width else end - width
            clean = tuple(a[:, :end] for a in history)
            value = bank.observe(*clean, start, end)
            require(
                np.allclose(data[:, j, k], value, atol=1e-10, rtol=1e-10),
                "删掉后续模拟改变成绩",
            )


def scores(a):
    n = a[..., 0]
    w = a[..., 1]
    gain = a[..., 2]
    risk = a[..., 3]
    grade = (
        np.log2(np.where(gain > 0, gain, 1.0))
        + 10 * (w - 0.5 * n) / (n + 20)
        - 10 * risk
    )
    return np.where((n > 0) & (gain > 0), grade, np.nan)


def spread(q, values, observed, signals):
    records = []
    groups = [q.kind.to_numpy() == kind for kind in "SCR"]
    g = scores(values)
    for k, width in enumerate((*LENGTHS, -1)):
        if width == -1:
            rankings = g[:, :, :, :3].mean(axis=-1)
            count = values[:, :, :, :3, 0].min(axis=-1)
        else:
            rankings = g[:, :, :, k]
            count = values[:, :, :, k, 0]
        for limit in MINIMA:
            active = (count >= limit).all(axis=0) & np.isfinite(rankings).all(axis=0)
            edge = rankings[1] - rankings[0]
            decisions = np.where(edge > 1e-10, 1.0, np.where(edge < -1.0e-10, 0.0, 0.5))
            for m, date in enumerate(signals):
                ratios = []
                samples = []
                for group in groups:
                    subset = active[:, m] & group
                    ratios.append(
                        decisions[subset, m].mean() if subset.any() else np.nan
                    )
                    samples.append(int(subset.sum()))
                total = active[:, m]
                all0 = decisions[total, m].mean() if total.any() else np.nan
                equal = np.nanmean(ratios) if sum(samples) else np.nan
                records.append(
                    dict(
                        signal=date,
                        cutoff=observed[m],
                        width=width,
                        minimum=limit,
                        samples=sum(samples),
                        nS=samples[0],
                        nC=samples[1],
                        nR=samples[2],
                        **dict(zip(LABELS, [equal, *ratios, all0], strict=True)),
                    )
                )
    return pd.DataFrame(records)


def main():
    init()
    clock = perf_counter()
    q, older = source(True)
    actual, today = source(False)
    require(actual.equals(q) and len(q) == 39528, "双侧排序方法未对齐")
    left = older["days"]
    right = today["days"]
    p0, x0 = calendar(left, 0)
    p1, x1 = calendar(right, len(left))
    periods = np.r_[x0, x1]
    cuts = np.r_[left[p0], right[p1]]
    dates = np.r_[left, right]
    asof = np.where(periods > 0, dates[periods - 1], "")
    require((asof <= cuts).all() and asof[len(x0)] == "20211231", "月度选择时间错位")
    table(DIR / "methods.csv", q)
    keys = q[["group", "gate"]].to_numpy(np.int32)
    data = np.zeros((2, len(q), len(periods), len(LENGTHS), 4))
    for at in range(0, len(q), 4096):
        rows = keys[at : at + 4096]
        for rank in range(2):
            past = histories(older, rows, rank)
            recent = histories(today, rows, rank)
            records = smooth.stitching([past], [recent])[0]
            stats = reverse(*records, periods, np.asarray(LENGTHS))
            verify(stats, records, periods)
            data[rank, at : at + len(rows)] = stats
            del recent, past, records
        print(at + len(rows), round(perf_counter() - clock, 1), flush=True)
    checks = spread(q, data, asof, cuts)
    table(DIR / "fractions.csv", checks)
    # 额外核对窗口得分定义的一致性。
    small = data[:, :72].reshape(-1, 4)
    check = utility.frame(pd.DataFrame(small, columns=bank.DAILY))[:, 0]
    use = small[:, 0] > 0
    require(
        np.allclose(check[use], scores(small)[use], rtol=1e-10, atol=1e-10),
        "分数口径漂移",
    )
    np.savez_compressed(
        DIR / "marks.npz",
        values=data,
        signal=cuts,
        observed=asof,
        stops=periods,
        old=p0,
        recent=p1,
        prior=left,
        days=right,
    )
    dump(
        DIR / "audit.json",
        dict(
            methods=len(q),
            points=len(cuts),
            files={
                s: digest(DIR / s)
                for s in ("marks.npz", "fractions.csv", "methods.csv")
            },
        ),
    )
    print(data.shape, round(perf_counter() - clock, 1), flush=True)


if __name__ == "__main__":
    main()
