"""从每个收盘重新开始，和持仓跨年不重置的逐年收益分开统计。"""

from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    bank,
    guarded,
    nested,
    period_bank as pb,
    rank_focus as rf,
    rank_train as tr,
    rolling,
    utility,
    windows,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = rf.DIR.parent / "periods"
FOCUS = (
    "s510",
    "r23400",
    "r23436",
    "r23700",
    "r8160",
    "r44232",
    "c105",
    "auto0",
    "auto24",
    "auto48",
    "auto504",
    "auto1008",
)


@njit(cache=True, parallel=True)
def calculate(route, large, picks, sold, opening, marks, starts, ends):
    result = np.empty((len(starts), 4))
    for i in prange(len(starts)):
        first = starts[i]
        stop = ends[i]
        cash = equity = high = 1.0
        left = 0.0
        dd = 0.0
        n = w = 0
        t = first
        while t < stop:
            active = route[t]
            if (
                active < 0
                or picks[active, t] < 0
                or t + 1 >= stop
                or sold[active, t] < 0
            ):
                t += 1
                continue
            j = picks[active, t]
            end = sold[active, t]
            fraction = 1.0 if large[t] else 0.5
            spent = cash * fraction
            left = cash - spent
            units = spent / opening[t + 1, j]
            for k in range(t + 1, min(end, stop)):
                equity = left + units * marks[k, j]
                high = max(high, equity)
                dd = max(dd, 1 - equity / high)
            if end >= stop:
                break
            realized = units * opening[end, j]
            cash = realized + left
            equity = cash
            high = max(high, equity)
            dd = max(dd, 1 - equity / high)
            n += 1
            w += int(realized > spent * (1 + 1e-12))
            t = end
        result[i, 0] = n
        result[i, 1] = w
        result[i, 2] = equity
        result[i, 3] = dd
    return result


def ranges(size):
    starts = []
    ends = []
    periods = []
    for width in [*windows.SPANS, 0]:
        first = np.arange(size - (width or 1))
        end = first + width + 1 if width else np.full(len(first), size)
        starts.extend(first.tolist())
        ends.extend(end.tolist())
        periods.extend([width] * len(first))
    return np.array(starts), np.array(ends), np.array(periods)


def annual(data, days):
    years = np.array([int(v[:4]) for v in days])
    boundary = np.flatnonzero(np.r_[True, years[1:] != years[:-1], True])
    rows = []
    for i in range(len(boundary) - 1):
        start, end = boundary[i : i + 2]
        values = rolling.stats(*data, int(start), int(end))
        rows.append(
            dict(
                year=int(years[start]),
                first=days[start],
                last=days[end - 1],
                **dict(zip(bank.DAILY, values, strict=True)),
            )
        )
    require(
        np.isclose(np.prod([v["equity"] for v in rows]), data[0][-1])
        and sum(v["n"] for v in rows) == data[1][-1],
        "跨年复利不一致",
    )
    return pd.DataFrame(rows)


def deepest(nav, days):
    peak = np.maximum.accumulate(nav)
    draw = 1 - nav / peak
    low = int(np.argmax(draw))
    begin = int(np.argmax(nav[: low + 1]))
    dates = np.flatnonzero(nav[low:] >= nav[begin] - 1e-12)
    end = low + int(dates[0]) if dates.size else -1
    return dict(
        high=days[begin],
        low=days[low],
        recovered=days[end] if end >= 0 else "",
        distance=low - begin,
        duration=end - begin if end >= 0 else len(nav) - 1 - begin,
        height=nav[begin],
        bottom=nav[low],
        dd=draw[low],
    )


def run():
    clock = perf_counter()
    _, plans, large = rf.build(False)
    require(rf.NAMES == FOCUS, "跟踪集合变化")
    summary = pd.read_csv(nested.read(rf.DIR, "comparison.csv"))
    original = pd.read_csv(guarded.DIR / "fixed/controls.csv")
    summary = pd.concat(
        [original[original.algo == "online"], summary], ignore_index=True
    )
    reference = pd.read_parquet(nested.read(windows.DIR, "accounts.parquet"))
    pieces = []
    checks = []
    records = []
    problems = []
    with pb.assets(False) as b:
        online = rolling.control(b.a)
        days = b.dates
        starts, ends, period = ranges(len(days))
        rng = np.random.default_rng(2026121604)
        for slot, label in enumerate((*FOCUS, "online")):
            base = online if label == "online" else b
            plan = plans[slot] if label != "online" else np.zeros(len(days), np.int16)
            weights = large if label != "online" else np.ones(len(days), bool)
            prices = (base.picks, base.sold, base.opening, base.mark)
            raw = calculate(plan, weights, *prices, starts, ends)
            df = pd.DataFrame(raw, columns=bank.DAILY)
            df[["n", "w"]] = df[["n", "w"]].astype(int)
            df["win"] = df.w / df.n.replace(0, np.nan)
            table0 = utility.annotate(df).assign(
                span=period,
                signal=days[starts],
                first=days[starts + 1],
                last=days[ends - 1],
                algo=label,
            )
            table0["combined"] = table0.combined.mask(table0.n.eq(0))
            pieces.append(table0)
            if label == "online":
                key = ["signal", "span", "first", "last"]
                ref = reference[reference.algo == "online"].set_index(key)
                require(
                    np.allclose(
                        table0.set_index(key).loc[ref.index, bank.DAILY],
                        ref[bank.DAILY],
                        atol=1e-10,
                        rtol=1e-10,
                    ),
                    "原线上基准与独立样本不符",
                )
            for entry in summary[summary.algo == label].itertuples():
                first = max(0, base.stamp(str(entry.begin) + "0101") - 1)
                current = table0[(table0.signal == days[first]) & table0.span.eq(0)]
                require(
                    len(current) == 1
                    and np.allclose(
                        current.iloc[0][bank.DAILY].to_numpy(float),
                        [getattr(entry, k) for k in bank.DAILY],
                        rtol=1e-10,
                        atol=1e-10,
                    ),
                    "年重启结果变化",
                )
            samples = rng.choice(np.arange(len(starts)), size=40, replace=False)
            for ix in [*samples, len(starts) - len(days) + 1]:
                start, stop = starts[ix], ends[ix]
                curve = tuple(
                    x[0]
                    for x in tr.simulate(
                        plan[None], weights[None], *prices, start, stop
                    )
                )
                actual = rolling.stats(*curve, 0, stop - start)
                require(
                    np.allclose(raw[ix], actual, atol=1e-10, rtol=1e-10),
                    "逐日流程与事件流程有差异",
                )
                checks.append(
                    dict(
                        algo=label,
                        begin=days[start],
                        end=days[stop - 1],
                        cases=len(curve[0]),
                    )
                )
                if start == 0 and stop == len(days):
                    records.append(annual(curve, days).assign(algo=label))
                    problems.append(dict(algo=label, **deepest(curve[0], days)))
            print(label, len(raw), round(perf_counter() - clock, 1), flush=True)
    data = pd.concat(pieces, ignore_index=True)
    yr = pd.concat(records, ignore_index=True).drop_duplicates(["year", "algo"])
    yr["win"] = yr.w / yr.n.replace(0, np.nan)
    require(len(yr) == 5 * (len(FOCUS) + 1), "缺少年收益")
    metrics = windows.compare(data)
    # combined 仅在双方有平仓时比较，收益和回撤包含空仓、未实现损益。
    files = {
        "comparison.csv": metrics,
        "drawdowns.csv": pd.DataFrame(problems).drop_duplicates("algo"),
        "annual.csv": yr,
        "checks.csv": pd.DataFrame(checks),
        "restarts.parquet": data,
    }
    for name, frame in files.items():
        table(DIR / name, frame)
    dump(
        DIR / "audit.json",
        dict(
            tests=len(data),
            checks=len(checks),
            files={s: digest(DIR / s) for s in files},
        ),
    )
    print(len(data), len(checks), flush=True)


def main():
    init()
    run()


if __name__ == "__main__":
    main()
