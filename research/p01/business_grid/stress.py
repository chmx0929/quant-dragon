"""价格延迟、双滑点、从空仓重启和配对区块重采样。"""

import numpy as np
import pandas as pd

from research.p01.roles.execution import BARS
from . import events, audit, design
from .attribution import CORE
from .settings import OUT, COST, csv, check, require

SCENARIOS = ("open", "0931", "0932", "0936", "0946", "1001", "1500")


def underwater(h):
    values = h.nav.to_numpy()
    draw = 1 - values / np.maximum.accumulate(np.r_[1.0, values])[1:]
    low = int(np.argmax(draw))
    peak = int(np.argmax(np.r_[1.0, values[: low + 1]]))
    level = values[peak - 1] if peak > 0 else 1.0
    above = np.flatnonzero(values[low:] >= level - 1e-12)
    recovery = low + above[0] if len(above) else None
    return dict(
        peak_day=h.day.iloc[peak - 1] if peak else "起始",
        bottom=h.day.iloc[low],
        recovered=h.day.iloc[recovery] if recovery is not None else "",
        underwater=(recovery if recovery is not None else len(h))
        - peak
        + (recovery is not None),
    )


def paired_bootstrap(source, target, *, length=20, count=20000, seed=20261215):
    """整个交易日配对重采样。报告相对期末资产倍数的分布，不做筛选后的显著性声明。"""
    left = np.asarray(source, dtype=float)
    right = np.asarray(target, dtype=float)
    require(left.shape == right.shape and len(left) >= length, "对照交易日不同")
    base = np.diff(np.log(np.r_[1.0, left]))
    rival = np.diff(np.log(np.r_[1.0, right]))
    n = len(left)
    rng = np.random.default_rng(seed)
    nblock, rem = divmod(n, length)
    starts = rng.integers(n, size=(count, nblock + 1))

    def agg(ret):
        cumulative = np.r_[0.0, np.cumsum(np.r_[ret, ret[:length]])]
        full = cumulative[starts[:, :-1] + length] - cumulative[starts[:, :-1]]
        return (
            full.sum(axis=1)
            + cumulative[starts[:, -1] + rem]
            - cumulative[starts[:, -1]]
        )

    diff = agg(rival - base)
    interval = np.exp(np.quantile(diff, [0.025, 0.5, 0.975]))
    return dict(
        block=length,
        draws=count,
        seed=seed,
        days=n,
        ratio=right[-1] / left[-1],
        low=interval[0],
        median=interval[1],
        high=interval[2],
        ahead=float((diff > 1e-10).mean()),
    )


def bar_panel():
    return np.load(OUT / "minute.npy", mmap_mode="r")


def exercise(x, b, s, bars, label, clocks=SCENARIOS):
    result = []
    for name in clocks:
        px = bars[BARS.index(name)] if name != "open" else None
        for extra in (0, 0.003):
            h, o = audit.trace(x, b, s, execution=px, cost=COST + extra)
            z = audit.summary(h, o)
            q = audit.slices(h, o)
            result.append(
                dict(
                    label=label,
                    mode=x.mode,
                    time=name,
                    cost=COST + extra,
                    **z,
                    **underwater(h),
                    train=q.loc["train", "equity"],
                    later=q.loc["later", "equity"],
                    last=q.loc["2026", "equity"],
                )
            )
    return result


def restarts(x, b, s, label):
    result = []
    a = x.a
    windows = {
        "later": (a.cuts[0] + 1, a.stop),
        "2026": (a.cuts[1] + 1, a.stop),
        "last47": (a.p.pos["20260923"], a.stop),
    }
    for year in range(2022, 2026):
        ix = [i for i, day in enumerate(a.p.days) if day.startswith(str(year))]
        windows[str(year)] = min(ix), max(ix) + 1
    for key, (left, right) in windows.items():
        h, o = audit.trace(x, b, s, start=left, until=right)
        result.append(
            dict(
                label=label,
                mode=x.mode,
                period=key,
                first=h.day.iloc[0],
                last=h.day.iloc[-1],
                days=len(h),
                **audit.summary(h, o),
            )
        )
    return result


def compare_nav(bank, days):
    blocks = []
    for s, t in (("online", "joint_fin"), ("online", "joint"), ("joint", "joint_fin")):
        for phase, sl in (
            ("full", 0),
            ("later", int(np.searchsorted(days, "20250101"))),
            ("2026", int(np.searchsorted(days, "20260101"))),
        ):
            for length in (10, 20, 40):
                left, right = bank[s], bank[t]
                blocks.append(
                    dict(
                        baseline=s,
                        alternative=t,
                        period=phase,
                        **paired_bootstrap(
                            left[sl:] / (left[sl - 1] if sl else 1.0),
                            right[sl:] / (right[sl - 1] if sl else 1.0),
                            length=length,
                        ),
                    )
                )
    return blocks


def main():
    check()
    a = events.assets()
    events.with_book(a, "base")
    bar = bar_panel()
    all_rows = []
    start = []
    nav = {}
    for mode in CORE:
        x = events.tape(a, mode, stock=True)
        b, s = design.BUY0, design.SELL0
        h, o = audit.trace(x, b, s)
        ref = pd.read_csv(OUT / f"{mode}_nav.csv", dtype={"day": str})
        require(
            h.day.equals(ref.day) and np.allclose(h.nav, ref.nav, atol=1e-10, rtol=0),
            "个股默认档不能还原",
        )
        nav[mode] = h.nav.to_numpy()
        all_rows.extend(exercise(x, b, s, bar, "fixed"))
        start.extend(restarts(x, b, s, "fixed"))
    blocks = compare_nav(nav, h.day.to_numpy())
    results = pd.DataFrame(all_rows)
    csv("execution.csv", results)
    csv("restarts.csv", pd.DataFrame(start))
    csv("bootstrap.csv", pd.DataFrame(blocks))
    hist = pd.DataFrame(dict(day=h.day, **nav))
    for mode, values in nav.items():
        hist[f"dd_{mode}"] = (
            1.0 - values / np.maximum.accumulate(np.r_[1.0, values])[1:]
        )
    csv("fixed_paths.csv", hist)
    print(
        results.loc[
            results.cost == COST,
            ["mode", "time", "n", "equity", "dd", "tail_missing", "missed", "delayed"],
        ]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


if __name__ == "__main__":
    main()
