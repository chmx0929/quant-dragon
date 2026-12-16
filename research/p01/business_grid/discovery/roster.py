"""年末、季末或月末从完整固定规则库选取，次日起交易。训练和观察均不借用未见价格。"""

from itertools import product
from time import perf_counter
import argparse
import numpy as np
import pandas as pd
from numba import njit

from . import allocations, bank, blend_grid as bg, gross, truncate, utility
from .common import init, table, dump, digest
from ..settings import require

GATES = (
    (8, 5, 1),
    (0, 0, 1),
    (4, 3, 1),
    (6, 4, 1),
    (7, 4, 1),
    (9, 5, 1),
    (10, 6, 1),
    (12, 7, 1),
    (16, 9, 1),
    (8, 4, 1),
    (8, 6, 1),
    (8, 5, 2),
    (8, 5, 5),
)
HOLD = ("每年", "半年", "每季", "每月")
DISTINCT = ("不同买点", "原序", "不同模板")
WIDTH = (3, 1, 2, 4, 5)
FIRST = (2023, 2024, 2025, 2026)
PRIMARY = ("每年", "combined", "不同买点", 3)


def directory():
    return gross.DIR / "roster"


def changes(dates, frequency):
    step = (12, 6, 3, 1)[HOLD.index(frequency)]
    months = np.array([int(t[:4]) * 12 + int(t[4:6]) - 1 for t in dates])
    spans = months // step
    ix = np.flatnonzero(spans[1:] != spans[:-1])
    return ix[months[ix] >= 2022 * 12 + 11]


def lineups(spec, score, method, width):
    values = np.asarray(score)
    order = np.argsort(-values, kind="stable")
    field = {"不同买点": "setup", "不同模板": "template"}.get(method)
    names = np.asarray(spec[field]) if field else np.arange(len(spec))
    chosen = []
    seen = set()
    for j in order:
        if values[j] < -1e7 or len(chosen) == width:
            break
        if names[j] in seen:
            continue
        chosen.append(int(j))
        seen.add(names[j])
    return chosen


@njit(cache=True)
def observer(count, wins, width, needed, lag):
    n, m = count.shape
    good = np.ones(count.shape, np.bool_)
    if width == 0:
        return good
    for i in range(n):
        history = np.zeros(m + 1, np.int16)
        for t in range(m - lag):
            c = count[i, t]
            w = wins[i, t]
            history[c] = w
            if c >= width:
                good[i, t + lag] = w - history[c - width] >= needed
    return good


def gates(bundle):
    return np.stack([observer(bundle[1], bundle[2], *s) for s in GATES])


def menus(b, bundle, calendar, keep=False):
    top = {}
    rows = []
    modes = []
    for freq in HOLD:
        dates = changes(calendar, freq)
        modes.append([int(t) for t in dates if t < b.size[1]])
    for t in sorted(set().union(*[set(e) for e in modes])):
        rank = bank.summarize(bundle, last=t + 1)
        if keep:
            short = rank.combined.rank(method="first", ascending=False)
            rows.append(
                rank.assign(day=b.dates[t], expert=np.arange(len(rank)), order=short)
            )
        for weight in utility.CHOICES:
            for method in DISTINCT:
                top[t, weight, method] = lineups(
                    b.book, rank[weight], method, max(WIDTH)
                )
    profiles = []
    path = []
    shifts = []
    n = b.size[1]
    days = b.dates
    for frequency, weight, method in product(HOLD, utility.CHOICES, DISTINCT):
        roster = np.full((max(WIDTH), n), -1, np.int16)
        at = modes[HOLD.index(frequency)]
        group = len(profiles)
        profiles.append(dict(cycle=frequency, weight=weight, diversity=method))
        for j, t in enumerate(at):
            chosen = top[t, weight, method]
            stop = at[j + 1] if j + 1 < len(at) else n
            roster[: len(chosen), t:stop] = np.asarray(chosen, np.int16)[:, None]
            if keep:
                shifts.append(
                    dict(
                        group=group,
                        day=days[t],
                        experts=" ".join(map(str, chosen)),
                        **profiles[-1],
                    )
                )
        path.append(roster)
    return np.stack(path), profiles, shifts, rows


@njit(cache=True)
def resolve(picks, order, eligibility, widths):
    r, h, d = order.shape
    actions = np.full((r * len(widths) * len(eligibility), d), -1, np.int16)
    for i in range(r):
        for t in range(d):
            if order[i, 0, t] < 0:
                continue
            for g in range(len(eligibility)):
                for k in range(h):
                    who = order[i, k, t]
                    if who < 0:
                        break
                    if picks[who, t] >= 0 and eligibility[g, who, t]:
                        for z in range(len(widths)):
                            if k < widths[z]:
                                actions[
                                    (i * len(widths) + z) * len(eligibility) + g, t
                                ] = who
                        break
    return actions


def config(profiles):
    rows = []
    for group, profile in enumerate(profiles):
        for width, gate in product(WIDTH, range(len(GATES))):
            size, need, wait = GATES[gate]
            rows.append(
                dict(
                    config=len(rows),
                    group=group,
                    **profile,
                    width=width,
                    gate=gate,
                    size=size,
                    needed=need,
                    lag=wait,
                )
            )
    return pd.DataFrame(rows)


def metrics(b, routes, begin, ids, method):
    start = b.stamp(str(begin) + "0101") - 1
    z = bank.summarize(bank.evaluate(b, routes, start))
    return z.assign(config=ids, begin=begin, method=method)


def since(b, route, year):
    return b.recheck(route, start=b.stamp(str(year) + "0101") - 1, miss=True)


def verify_prefix(b, bundle, order, enabled, routes, extensive):
    checks = []
    calendar = b.dates
    cuts = np.r_[
        changes(calendar, "每年"),
        changes(calendar, "半年") if extensive else [],
        len(calendar) - 9,
    ]
    for cut in np.unique(cuts).astype(int):
        stop = cut + 1
        child = truncate.truncate(b, stop)
        shrink = allocations.series(child)
        for a, c in zip(bundle, shrink, strict=True):
            require(np.array_equal(a[:, :stop], c), "虚拟账户截断异常")
        rules = gates(shrink)
        lineup = menus(child, shrink, calendar)[0]
        require(
            np.array_equal(enabled[:, :, :stop], rules)
            and np.array_equal(order[:, :, :stop], lineup),
            "切断后的观察开关、选手或权重有变",
        )
        short = resolve(child.picks, lineup, rules, np.asarray(WIDTH))
        require(np.array_equal(routes[:, :stop], short), "切断后拟单路线变化")
        checks.append(
            dict(
                through=calendar[cut], days=stop, profiles=len(short), experts=b.size[0]
            )
        )
    return checks


def independent(history, day, count, wins, active):
    for k, g in enumerate(GATES):
        size, needed, lag = g
        upto = max(day - lag + 1, 0)
        if size == 0:
            continue
        n = count[:, :upto]
        w = wins[:, :upto]
        for expert in history:
            closed = np.flatnonzero(np.diff(n[expert], prepend=0))
            ok = (
                len(closed) < size
                or np.diff(w[expert], prepend=0)[closed[-size:]].sum() >= needed
            )
            require(ok == active[k, expert, day], "只读模拟卖单确认的开关有差异")


def reference(b, bundle, enabled, profiles, order, routes):
    folder = gross.DIR / "switch/menu/calendar"
    original = pd.read_csv(folder / "members.csv", dtype=str)
    q = pd.read_csv(folder / "options.csv")
    k = q.index[
        (q.family == "技术")
        & (q.weight == "combined")
        & (q.diversity == "不同买点")
        & (q.top == 3)
        & (q.vote == "首个信号")
    ]
    require(len(k) == 1 and k[0] == 29, "年度规则与原库不一致")
    for i in changes(b.dates, "每年"):
        tags = original.loc[29, b.dates[i][:4]]
        require(tags == " ".join(map(str, order[0, :3, i])), "年末优先序有差异")
    require(tuple(profiles[0].values()) == PRIMARY[:3], "主方案配置索引变动")
    s = bank.summarize(bank.evaluate(b, routes[[1]], b.stamp("20230101") - 1)).iloc[0]
    known = pd.read_parquet(folder / "rankings.parquet").loc[29]
    for c in gross.METRICS:
        require(
            abs(float(known["2026_" + c]) - s[c]) < 1e-9, "技术29主路径历史核对失败"
        )
    rng = np.random.default_rng(202612)
    for d in rng.integers(2, b.size[1], size=28):
        independent(
            rng.integers(0, b.size[0], size=18), d, bundle[1], bundle[2], enabled
        )


def evaluate(b, folder, check=False):
    start = perf_counter()
    bundle = allocations.series(b)
    order, profiles, shifts, rank = menus(b, bundle, b.dates, True)
    enabled = gates(bundle)
    routes = resolve(b.picks, order, enabled, np.asarray(WIDTH))
    choices = config(profiles)
    require(
        len(choices) == len(routes)
        and tuple(choices.loc[0, ["cycle", "weight", "diversity", "width"]]) == PRIMARY,
        "主比较改变",
    )
    if check:
        reference(b, bundle, enabled, profiles, order, routes)
    checks = verify_prefix(b, bundle, order, enabled, routes, check)
    table(folder / "prefix.csv", pd.DataFrame(checks))
    table(folder / "config.csv", choices)
    table(folder / "members.csv", pd.DataFrame(shifts))
    table(folder / "rankings.parquet", pd.concat(rank, ignore_index=True))
    np.savez_compressed(
        folder / "calendar.npz",
        routes=routes,
        order=order,
        enabled=enabled,
        nav=bundle[0],
        count=bundle[1],
        wins=bundle[2],
    )
    print(
        "aligned",
        len(choices),
        len(checks),
        round(perf_counter() - start, 1),
        flush=True,
    )
    curves = []
    reports = []
    transactions = []
    qc = []
    for year in FIRST:
        t = b.stamp(str(year) + "0101") - 1
        frozen = resolve(
            b.picks,
            np.repeat(order[:1, :, t : t + 1], b.size[1], axis=2),
            enabled,
            np.asarray(WIDTH),
        )
        for tag, schedule in (("定期重选", routes), ("冻结名单", frozen)):
            result = metrics(b, schedule, year, np.arange(len(schedule)), tag)
            reports.append(result)
            ids = [0, 1]
            if check:
                ids.extend(
                    [
                        *result.combined.nlargest(2).index,
                        *np.random.default_rng(year).integers(len(schedule), size=3),
                    ]
                )
            for ix in np.unique(ids):
                daily, orders = since(b, schedule[ix], year)
                row = dict(method=tag, begin=year, config=int(ix))
                cur = gross.measure(daily, orders)
                require(
                    all(
                        np.isclose(
                            cur[c],
                            result.at[ix, c],
                            atol=1e-10,
                            rtol=1e-10,
                            equal_nan=True,
                        )
                        for c in gross.METRICS
                    ),
                    "独立逐日核对失败",
                )
                if len(orders):
                    ok = orders.entry.ne("") & orders.exit.ne("")
                    require(
                        (orders.loc[ok, "entry"] < orders.loc[ok, "exit"]).all(),
                        "T+1 错误",
                    )
                    tx = orders.assign(**row)
                    transactions.append(tx)
                curves.append(daily.assign(**row))
                qc.append(dict(**row, **cur))
        print(year, len(qc), round(perf_counter() - start, 1), flush=True)
    out = pd.concat(reports, ignore_index=True).merge(
        choices, on="config", validate="many_to_one"
    )
    for path, z in (
        ("scores.csv", out),
        ("orders.parquet", pd.concat(transactions, ignore_index=True)),
        ("daily.parquet", pd.concat(curves, ignore_index=True)),
        ("checked.csv", pd.DataFrame(qc)),
    ):
        table(folder / path, z)
    dump(
        folder / "audit.json",
        dict(
            tests=len(qc),
            cutoffs=len(checks),
            profiles=len(choices),
            periods=len(out),
            files={
                p.name: digest(p)
                for p in folder.iterdir()
                if p.suffix in (".npz", ".csv", ".parquet")
            },
        ),
    )
    print(
        out[(out.config < 2) & (out.method == "定期重选")][
            ["begin", "config", "n", "w", "win", "equity", "dd"]
        ]
        .round(5)
        .to_string(index=False),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--all", action="store_true")
    opts = cli.parse_args()
    init()
    with bg.active("lagged"):
        b = bank.restore("menu" if opts.all else "technical")
        evaluate(b, directory() / ("expanded" if opts.all else "base"), not opts.all)


if __name__ == "__main__":
    main()
