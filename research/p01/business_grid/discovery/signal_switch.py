"""按历史信号生成单仓决策，在同一主板范围内复算收益、胜率和回撤。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    bank,
    nested,
    rank_train as tr,
    rank_changes as rc,
    signal_kernel as sk,
    signal_ranks as sr,
    signal_history as sh,
    relearn as rl,
)
from .common import init, digest, table, dump
from ..settings import require

DIR = sh.DIR / "switch"
NAMES = ("首位", "次位", "第三", "第四", "首个有信号", "前二优先次位")
ACTIONS = ("强用次位", "强用次位弱减半", "强用首位弱空仓", "强用首位弱减半")
YEARS = ((2018, 2019, 2020, 2021), (2022, 2023, 2024, 2025, 2026))


def policy(names):
    rows = [("固定", k) for k in NAMES]
    rows.extend(
        [
            (f"正分超过{p}%", s)
            for s in ("首位弱减半", "次位弱减半", "强用次位弱减半")
            for p in (25, 50)
        ]
    )
    rows.extend([(name, pattern) for name in names for pattern in ACTIONS])
    return (
        pd.DataFrame(rows, columns=["state", "rotation"])
        .rename_axis("policy")
        .reset_index()
    )


def methods():
    return (
        pd.DataFrame(sh.GATES, columns=["closed", "wins"])
        .rename_axis("gate")
        .reset_index()
    )


def load(stage, x, records=None, ranks=None):
    data = sh.load(stage, records)
    with np.load(nested.read(ranks or sr.DIR, stage + ".npz")) as f:
        require(
            np.array_equal(f["days"], data["days"])
            and np.array_equal(x.days, f["days"]),
            "信号交易日有异",
        )
        clocks = f["source"]
        leaders = f["picks"]
        support = f["positive"]
    return (
        clocks,
        leaders,
        support,
        data["gates"],
        *x.prices,
        np.ascontiguousarray(x.view[2]),
    )


def direct(supply, ordinal, gate, policy_id):
    clocks, leaders, positive, gates, pick, sold, opened, mark, market = supply
    q = ordinal // len(clocks)
    ix = clocks[ordinal % len(clocks)]
    raw = leaders[q, ix].copy()
    raw[ix < 0] = -1
    count, pos = positive[q, ix].astype(int).T
    t = np.arange(len(ix))
    valid = gates[gate, raw, t[:, None]] & (pick[raw, t[:, None]] >= 0)
    raw[~valid] = -1
    high = np.ones(len(ix), bool)
    if policy_id < 4:
        use = raw[:, policy_id]
    elif policy_id == 4:
        use = raw[t, (raw >= 0).argmax(axis=1)]
    elif policy_id == 5:
        use = np.where(raw[:, 1] >= 0, raw[:, 1], raw[:, 0])
    elif policy_id < 12:
        a, b = divmod(policy_id - 6, 2)
        high = (pos * (2 if b else 4) > count) & (ix >= 0)
        use = raw[:, a] if a < 2 else np.where(high, raw[:, 1], raw[:, 0])
    else:
        f, u = divmod(policy_id - 12, 4)
        test = market[:, f]
        use = np.where(test, raw[:, 1], raw[:, 0])
        if u in (1, 3):
            high = test
        if u == 3:
            use = np.where(test, raw[:, 0], raw[:, 1])
        if u == 2:
            use = np.where(test, raw[:, 0], -1)
    return use, high


def confirm(x, supply, hits, years, rng, limit=90):
    trace = []
    picks, sold, op, mark = x.prices
    for i in range(limit):
        a, g, v, j = [int(rng.integers(0, d)) for d in hits.shape[:4]]
        year = years[j]
        if i == 0:
            a = g = v = j = 0
            year = years[0]
        step = max(0, int(x.days.searchsorted(str(year) + "0101")) - 1)
        plan, large = direct(supply, a, g, v)
        ids, ready = sk.schedule(a, *supply[:4], picks, supply[-1], g)
        p, q = sk.deploy(ids, ready, supply[-1], v)
        require(
            np.array_equal(plan, p) and np.array_equal(large[plan >= 0], q[plan >= 0]),
            "信号切换有异",
        )
        nav = tr.simulate(
            plan[None], large[None], picks, sold, op, mark, step, len(plan)
        )
        expected = bank.summarize(nav).loc[0, bank.DAILY].to_numpy(float)
        require(
            np.allclose(expected, hits[a, g, v, j], atol=1e-11, rtol=1e-11),
            "独立权益复核差异",
        )
        events = rc.recheck(plan, large, x.prices, step, x.days, x.codes, expected)
        trace.append(
            dict(
                year=year,
                ranking=a,
                gate=g,
                policy=v,
                entries=len(events),
                n=int(expected[0]),
                equity=expected[2],
            )
        )
    return pd.DataFrame(trace)


def validate_sets(x, stage):
    require(
        len(x.book) == 576 and x.view[2].shape == (len(x.days), 18),
        "观察策略或市场维数发生变化",
    )
    require((x.days[0] < "20220101") == (stage == "past"), "观察日分段错位")
    require(np.all(np.diff(x.days.astype(int)) > 0), "交易日历未排序")


def evaluate(x, stage, supply, dest, limit=0):
    validate_sets(x, stage)
    start = perf_counter()
    rng = np.random.default_rng(sh.SEED)
    years = YEARS[int(stage == "recent")]
    points = np.maximum(
        np.searchsorted(x.days, [str(y) + "0101" for y in years]) - 1, 0
    )
    kinds = policy(x.view[1])
    grid = sr.grid()
    n = limit or len(grid)
    require(n <= len(grid) and len(methods()) == len(supply[3]), "回测参数数目有误")
    dest.mkdir(parents=True, exist_ok=True)
    table(dest / "rankings.csv", grid.iloc[:n])
    table(dest / "policies.csv", kinds)
    table(dest / "gates.csv", methods())
    out = np.lib.format.open_memmap(
        dest / "scores.npy",
        mode="w+",
        dtype=np.float64,
        shape=(n, len(methods()), len(kinds), len(years), 4),
    )
    for k in range(0, n, 96):
        idx = np.arange(k, min(k + 96, n), dtype=np.int32)
        out[k : k + len(idx)] = sk.curves(idx, *supply, points, len(kinds))
        if k % 384 == 0 or k + len(idx) >= n:
            print(stage, k + len(idx), n, round(perf_counter() - start, 2), flush=True)
    out.flush()
    checks = confirm(x, supply, out, years, rng)
    table(dest / "checks.csv", checks)
    print(stage, out[0, 0, 0].round(4).tolist(), len(checks), flush=True)
    require(
        np.isfinite(out).all()
        and (out[..., 1] <= out[..., 0]).all()
        and (out[..., 3] <= 1 + 1e-12).all(),
        "组合回放异常",
    )
    files = ["scores.npy", "checks.csv", "policies.csv", "gates.csv", "rankings.csv"]
    dump(
        dest / "audit.json",
        dict(
            years=years,
            shape=list(out.shape),
            elapsed=round(perf_counter() - start, 2),
            source=digest(__file__),
            engine=digest(sk.__file__),
            files={k: digest(dest / k) for k in files},
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--limit", type=int, default=0)
    cli.add_argument("--stage", choices=rl.STAGES)
    args = cli.parse_args()
    init()
    for stage in [args.stage] if args.stage else rl.STAGES:
        x = sh.original(stage == "past")
        dest = DIR / ("trial" if args.limit else "all") / stage
        supply = load(stage, x)
        evaluate(x, stage, supply, dest, args.limit)


if __name__ == "__main__":
    main()
