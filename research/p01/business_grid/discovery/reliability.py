"""检验集中度、错过成交和日期成组重采样。均为回测后的压力情景。"""

from contextlib import contextmanager
import argparse

from numba import njit, prange
import numpy as np
import pandas as pd

from . import bank, blend_grid as bg, cascade, gross, manual, reference, utility
from .common import init, table, digest, dump
from ..settings import require

TESTED = ("c447", "c308", "c87", "c0", "c2", "c3", "c312", "c299")
ALTS = ("fixed_14_567", "fixed_567_14", "fixed_259_14_567", "variable_14_259_567")
FIRST = (2022, 2023, 2025)
SEED = 1704053


def panel_values(h, o):
    require(h.day.is_monotonic_increasing and h.day.is_unique, "日期错位")
    entry = o[o.entry.ne("") & o.exit.ne("")]
    sales = set(entry.exit)
    won = set(entry.loc[entry.net > 0, "exit"])
    require(len(sales) == len(entry), "单账户每日多次卖出")
    cash = h.nav.to_numpy()
    return np.stack(
        [cash / np.r_[1.0, cash[:-1]], h.day.isin(sales), h.day.isin(won)], axis=1
    )


@njit(cache=True, parallel=True)
def block_paths(states, maps):
    m = len(maps)
    n = len(states)
    out = np.empty((n, m, 5))
    for k in prange(n * m):
        i = k // m
        r = k % m
        eq = peak = 1.0
        loss = 0.0
        trades = wins = 0
        for point in maps[r]:
            eq *= states[i, point, 0]
            peak = max(peak, eq)
            loss = max(loss, 1.0 - eq / peak)
            trades += int(states[i, point, 1])
            wins += int(states[i, point, 2])
        out[i, r, 0] = eq
        out[i, r, 1] = wins / trades if trades else np.nan
        out[i, r, 2] = loss
        out[i, r, 3] = utility.scores(eq, trades, wins, loss)[0]
        out[i, r, 4] = trades
    return out


def generate(h, n, month, rng):
    slots = pd.factorize(h.day.astype(str).str[:6], sort=False)[0]
    blocks = [np.flatnonzero(slots == key) for key in range(max(slots) + 1)]
    total = len(blocks)
    size = len(h)
    # 以真实自然月份为段，所有方案同步选取同一批起始月。末尾超额交易日直接裁掉。
    maps = np.empty((n, size), np.int32)
    for b in range(n):
        offset = 0
        while offset < size:
            start = int(rng.integers(total))
            for j in range(month):
                active = blocks[(start + j) % total]
                amount = min(size - offset, len(active))
                maps[b, offset : offset + amount] = active[:amount]
                offset += amount
                if offset == size:
                    break
    return maps


def read(label):
    loc = gross.DIR / label
    h = pd.read_parquet(loc / "daily.parquet")
    o = pd.read_parquet(loc / "orders.parquet")
    brief = pd.read_csv(loc / "comparison.csv", float_precision="round_trip")
    return h, o, brief


def parts(label, start, tables):
    out = []
    for q in tables:
        use = q[q.algo.eq(label) & q.begin.eq(start)].copy()
        require(len(use) > 0, "所选方案时段不存在 " + str([label, start]))
        out.append(use)
    return *out[:2], out[2].iloc[0]


def margins(accounts, year, table0, out, rounds):
    names = list(accounts)
    values = []
    score = []
    for i, name in enumerate(names):
        h, o, s = parts(name, year, table0)
        if i == 0:
            calendar = h.copy()
        require(h.day.tolist() == calendar.day.tolist(), "配对交易日不同")
        values.append(panel_values(h, o))
        score.append([s.equity, s.win, s.dd, s.combined, s.n])
    series = np.stack(values)
    # 前一年最后一个收盘只用于提交首张订单，不能当作一个单独月份进行抽样。
    if calendar.day.iat[0][:4] < str(year):
        require(
            np.all(series[:, 0] == np.array([1.0, 0.0, 0.0])), "第一个年末必须空仓起步"
        )
        calendar = calendar.iloc[1:].reset_index(drop=True)
        series = series[:, 1:].copy()
    gold = np.array(score)
    check = block_paths(series, np.arange(len(calendar), dtype=np.int32)[None, :])[:, 0]
    require(
        np.allclose(check, gold, rtol=1e-10, atol=1e-10), "逐日序列与原始净值不一致"
    )
    report = []
    for length in (1, 3, 6):
        rng = np.random.default_rng(SEED + year * 8 + length)
        windows = generate(calendar, rounds, length, rng)
        data = block_paths(series, windows)
        for i, name in enumerate(names):
            mask = (data[i, :, 4] > 0) & (data[0, :, 4] > 0)
            for delta in (False, True):
                if delta and i == 0:
                    continue
                metrics = data[i, mask] - (data[0, mask] if delta else 0.0)
                stats = dict(
                    begin=year,
                    algo=name,
                    months=length,
                    valid=len(metrics),
                    delta=delta,
                )
                for j, key in enumerate(("equity", "win", "dd", "utility")):
                    q = metrics[:, j]
                    for z in (5, 25, 50, 75, 95):
                        stats[key + str(z)] = np.percentile(q, z)
                    if delta:
                        stats[key + "_ahead"] = float(
                            np.mean(q < 0.0 if key == "dd" else q > 0.0)
                        )
                report.append(stats)
        print("resample", year, length, rounds, flush=True)
    return report


@contextmanager
def candidates(src):
    a = bg.sources("lagged")
    if src == "focus":
        estimates = pd.read_csv(cascade.root() / "pool.csv")
        with cascade.book(a, estimates) as (b, _):
            yield b
    elif src == "handoff":
        yield bank.restore("technical", a)
    else:
        raise ValueError(src)


def cuts(src, targets, random_count, table0):
    dest = gross.DIR / src
    keys = pd.read_csv(dest / "plans.csv").algo.tolist()
    assignments = np.load(dest / "assignments.npy")
    meter = []
    risk = []
    rng = np.random.default_rng(SEED)
    with candidates(src) as b:
        for name in targets:
            r = assignments[keys.index(name)]
            for year in FIRST:
                first = 0 if year == 2022 else b.stamp(str(year) + "0101") - 1
                h, o, expected = parts(name, year, table0)
                closed = o[o.entry.ne("") & o.exit.ne("")]
                sorted_orders = closed[closed.net > 0].sort_values(
                    "net", ascending=False
                )
                worst = closed.loc[closed.net < 0].sort_values("net")
                for count in (0, 1, 3, 5, -1, -3):
                    if abs(count) > len(worst if count < 0 else sorted_orders):
                        continue
                    altered = r.copy()
                    chosen = (worst if count < 0 else sorted_orders).head(abs(count))
                    altered[chosen.t.to_numpy() - b.a.begin] = -1
                    hs, os = b.recheck(altered, first, miss=True)
                    logs = gross.measure(hs, os)
                    if not count:
                        require(
                            np.isclose(logs["equity"], expected.equity),
                            "原账户无法复现",
                        )
                    meter.append(
                        dict(
                            algo=name,
                            begin=year,
                            skip=count,
                            dates=" ".join(chosen.signal.tolist()),
                            **logs,
                        )
                    )
                # 固定策略路线，对已发生的交易随机置空三个信号日，其余日期逐日重新决定。
                for size in (1, 3, 5):
                    t = closed.t.to_numpy() - b.a.begin
                    if len(t) < size:
                        continue
                    ids = rng.random((random_count, len(t))).argsort(axis=1)[:, :size]
                    array = np.broadcast_to(r, (random_count, len(r))).copy()
                    array[np.arange(random_count)[:, None], t[ids]] = -1
                    samples = bank.summarize(bank.evaluate(b, array, start=first))
                    baseline = parts("online", year, table0)[2]
                    quant = dict(
                        begin=year,
                        algo=name,
                        miss=size,
                        trials=random_count,
                        fraction=float(samples.combined.gt(baseline.combined).mean()),
                    )
                    for c in ("win", "equity", "dd"):
                        for z in (5, 50, 95):
                            quant[c + str(z)] = float(np.percentile(samples[c], z))
                    risk.append(quant)
            print("skip", name, flush=True)
    return meter, risk


def controls(tables):
    rows = []
    a = bg.sources("lagged")
    acct = manual.Account(a)
    rule = reference.set_control(acct, "all")
    for y in FIRST:
        first = (
            a.begin
            if y == 2022
            else a.begin
            + int(np.searchsorted(a.market.day.to_numpy(), str(y) + "0101"))
            - 1
        )
        h, o, q = parts("online", y, tables)
        positives = o[o.net > 0].sort_values("net", ascending=False)
        negatives = o[o.net < 0].sort_values("net")
        for skip in (0, 1, 3, 5, -1, -3):
            chosen = (negatives if skip < 0 else positives).head(abs(skip))
            reject = set(chosen.signal)
            rules = {d: rule for d in h.day if d not in reject}
            hn, on = gross.exact(acct, rules, begin=first, keep_misses=True)
            metrics = gross.measure(hn, on)
            if not skip:
                require(np.isclose(metrics["equity"], q.equity), "原基准重放不符")
            rows.append(
                dict(
                    algo="online",
                    begin=y,
                    skip=skip,
                    dates=" ".join(chosen.signal.tolist()),
                    **metrics,
                )
            )
    return rows


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--rounds", type=int, default=5000)
    cli.add_argument("--errors", type=int, default=2000)
    opt = cli.parse_args()
    init()
    a = read("focus")
    b = read("handoff")
    tables = [
        pd.concat([x, y[y.algo.ne("online")]], ignore_index=True)
        for x, y in zip(a, b, strict=True)
    ]
    base = gross.DIR / "reliability"
    report = []
    paths = ["online", *TESTED, *ALTS]
    for y in FIRST:
        report.extend(margins(paths, y, tables, base, opt.rounds))
    df = pd.DataFrame(report)
    table(base / "blocks.csv", df)
    with bg.active("lagged"):
        exposure = controls(tables)
        risk = []
        for src, group in (("focus", TESTED), ("handoff", ALTS)):
            scenarios, random = cuts(src, group, opt.errors, tables)
            exposure.extend(scenarios)
            risk.extend(random)
    check = utility.annotate(pd.DataFrame(exposure))
    table(base / "orders_removed.csv", check)
    table(base / "misses.csv", pd.DataFrame(risk))
    dump(
        base / "coverage.json",
        dict(
            seed=SEED,
            tests=len(report),
            removed=len(exposure),
            main=opt.rounds,
            missed=opt.errors,
            sha=digest(base / "blocks.csv"),
        ),
    )
    print(
        check.query("algo in ['c447','c308','online'] and begin==2025 and skip>=0")[
            ["algo", "skip", "win", "equity", "dd"]
        ]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


if __name__ == "__main__":
    main()
