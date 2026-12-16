"""两仓独立，第一仓优先。排序替换不改变原有卖出。"""

from itertools import product
from time import perf_counter
import argparse
import numpy as np
import pandas as pd
from numba import njit, prange
from . import bank, basket, enriched, rank_slots as slots, rolling, roster
from .common import init, table, digest, dump
from ..settings import require

STYLES = ("首仓优先", "每晚一单", "次仓只选后位", "轮流优先", "固定名次")
GATES = (0, 1, 3, 4, 5, 6, 7, 9)
WEIGHTS = (2 / 3, 0.5, 0.6, 0.7, 0.75, 0.8, 1 / 3)
WIDTHS = (3, 2, 5)


def presets(groups, all_groups):
    gates = GATES if all_groups else (0, 1)
    subset = groups[groups.diversity != "不同模板"]
    if not all_groups:
        subset = subset[
            (subset.weight == "combined") & (subset.diversity == "不同买点")
        ]
    subset = subset[subset.gate.isin(gates)]
    rows = []
    for row in subset.itertuples():
        for width, how, unique in product(WIDTHS, range(len(STYLES)), (False, True)):
            if how == 4 and width != 2:
                continue
            r = dict(
                block=len(rows),
                group=row.group,
                gate=row.gate,
                width=width,
                style=how,
                themes=unique,
                cycle=row.cycle,
                weight=row.weight,
                diversity=row.diversity,
                condition=STYLES[how],
                size=row.size,
                needed=row.needed,
                lag=row.lag,
            )
            rows.append(r)
    return pd.DataFrame(rows)


@njit(cache=True)
def book(
    order,
    active,
    width,
    method,
    themes,
    picks,
    sold,
    classes,
    opening,
    mark,
    start,
    stop,
):
    length = stop - start
    plan = np.full((2, length), -1, np.int16)
    paths = np.ones((2, length), np.float64)
    stats = np.zeros((2, length), np.int16)
    stock = np.full(2, -1, np.int32)
    key = np.full(2, -1, np.int32)
    unit = np.zeros(2, np.float64)
    due = np.full(2, -1, np.int32)
    cash = np.ones(2, np.float64)
    total = won = first = 0
    for t in range(start, stop):
        d = t - start
        for i in (0, 1):
            if d > 0:
                k = plan[i, d - 1]
                if k >= 0 and sold[k, t - 1] >= 0:
                    stock[i] = picks[k, t - 1]
                    key[i] = classes[k, t - 1]
                    unit[i] = cash[i] / opening[t, stock[i]]
                    due[i] = sold[k, t - 1]
            if due[i] == t:
                value = unit[i] * opening[t, stock[i]]
                total += 1
                won += int(value > cash[i] * (1 + 1e-12))
                cash[i] = value
                stock[i] = key[i] = due[i] = -1
                unit[i] = 0.0
            paths[i, d] = cash[i] if stock[i] < 0 else unit[i] * mark[t, stock[i]]
        stats[0, d] = total
        stats[1, d] = won
        if stock[0] >= 0 and stock[1] >= 0:
            continue
        pos = first if method == 3 else 0
        for r in range(width):
            k = order[r, t]
            if k < 0 or not active[k, t]:
                continue
            j = picks[k, t]
            if j < 0 or j == stock[0] or j == stock[1]:
                continue
            label = classes[k, t]
            if themes and (label == key[0] or label == key[1]):
                continue
            repeat = False
            for i in (0, 1):
                m = plan[i, d]
                if m >= 0 and (j == picks[m, t] or (themes and label == classes[m, t])):
                    repeat = True
            if repeat:
                continue
            used = False
            for q in (0, 1):
                s = (pos + q) % 2
                if method == 4 and r != s:
                    continue
                if method == 2 and s == 1 and r == 0:
                    continue
                if stock[s] < 0 and plan[s, d] < 0 and cash[s] > 0:
                    plan[s, d] = k
                    used = True
                    if method == 3:
                        first = 1 - s
                    break
            if method == 1 and used:
                break
            if (stock[0] >= 0 or plan[0, d] >= 0) and (
                stock[1] >= 0 or plan[1, d] >= 0
            ):
                break
    return paths, stats, plan


@njit(parallel=True, cache=True)
def batch(
    cfg, weights, order, active, picks, sold, classes, opening, mark, start, stop
):
    out = np.empty((len(cfg) * len(weights), 4), np.float64)
    for i in prange(len(cfg)):
        group, gate, width, kind, theme = cfg[i]
        path, state, _ = book(
            order[group],
            active[gate],
            width,
            kind,
            bool(theme),
            picks,
            sold,
            classes,
            opening,
            mark,
            start,
            stop,
        )
        for j in range(len(weights)):
            x = weights[j]
            peak = 1.0
            dd = 0.0
            nav = 1.0
            for t in range(path.shape[1]):
                nav = path[0, t] * x + path[1, t] * (1.0 - x)
                peak = max(peak, nav)
                dd = max(dd, 1 - nav / peak)
            k = i * len(weights) + j
            out[k, 0] = state[0, -1]
            out[k, 1] = state[1, -1]
            out[k, 2] = nav
            out[k, 3] = dd
    return out


def raw(b, classes, order, active, cfg, start, stop):
    return book(
        order[cfg.group],
        active[cfg.gate],
        cfg.width,
        cfg.style,
        cfg.themes,
        b.picks,
        b.sold,
        classes,
        b.opening,
        b.mark,
        start,
        stop,
    )


def inspect(b, classes, order, active, cfg, start, stop):
    v, z, plans = raw(b, classes, order, active, cfg, start, stop)
    tickets = []
    occupied = np.full_like(plans, -1)
    topics = occupied.copy()
    for i in range(2):
        route = np.full(b.size[1], -1, np.int16)
        route[start:stop] = plans[i]
        daily, tx = b.recheck(route, start, stop, True)
        require(
            np.allclose(daily.nav, v[i], rtol=1e-10, atol=1e-10)
            and np.array_equal(daily.bids, plans[i] >= 0),
            "每仓逐日独立验证失败",
        )
        if not len(tx):
            continue
        tickets.append(tx.assign(slot=i))
        for row in tx.itertuples():
            at = b.stamp(row.signal)
            last = (b.stamp(row.exit) if row.exit else stop) if row.entry else at + 1
            require(
                row.expert in order[cfg.group, : cfg.width, at]
                and active[cfg.gate, row.expert, at],
                "未激活的策略发出指令",
            )
            require(
                not row.entry
                or b.stamp(row.entry) == at + 1
                and (not row.exit or row.entry < row.exit),
                "非预期开仓日或 T+0",
            )
            occupied[i, at - start : last - start] = row.j
            topics[i, at - start : last - start] = row.k
    for marks in [occupied, topics] if cfg.themes else [occupied]:
        require(
            not ((marks[0] >= 0) & (marks[0] == marks[1])).any(),
            "同一证券或同一概念重复",
        )
    path = cfg.portion * v[0] + (1 - cfg.portion) * v[1]
    data = pd.DataFrame(
        dict(
            day=b.dates[start:stop], nav=path, n=z[0], w=z[1], slot_0=v[0], slot_1=v[1]
        )
    )
    trades = pd.concat(tickets, ignore_index=True)
    closed = trades[trades.exit.ne("")]
    counts = closed.groupby("exit").size().reindex(data.day, fill_value=0).cumsum()
    wins = (
        closed.net.gt(0)
        .groupby(closed.exit)
        .sum()
        .reindex(data.day, fill_value=0)
        .cumsum()
    )
    require(
        np.array_equal(counts, data.n) and np.array_equal(wins, data.w),
        "逐笔胜负日期错误",
    )
    return data, trades


def reference(frame, key):
    control = pd.read_parquet(slots.root(key) / "scores.parquet")
    sample = frame[(frame.portion == 0.5) & (frame["style"].isin([3, 4]))]
    sample = sample.assign(kind=np.where(sample["style"] == 3, 1, 2))
    available = control[(control.seats == 2) & control.kind.isin([1, 2])]
    x = sample.merge(
        available,
        on=["group", "gate", "themes", "kind", "width", "begin"],
        suffixes=("", "_ref"),
        validate="one_to_one",
    )
    require(
        len(x) == len(sample)
        and all(
            np.allclose(x[c], x[c + "_ref"], atol=1e-10, rtol=1e-10) for c in bank.DAILY
        ),
        "等分两仓对照有别",
    )
    return len(x)


def evaluate(b, key, full):
    tic = perf_counter()
    out = roster.directory() / "tiered" / key
    order, active, cfg = slots.load(slots.source(key))
    classes = basket.contexts(b)
    groups = cfg[cfg.width == 3].copy()
    grid = presets(groups, full)
    a = grid[["group", "gate", "width", "style", "themes"]].to_numpy(np.int32)
    frame = grid.merge(pd.DataFrame(dict(portion=WEIGHTS)), how="cross")
    frame["id"] = np.arange(len(frame))
    require(
        (
            frame.group.iloc[0],
            frame.gate.iloc[0],
            frame.width.iloc[0],
            frame["style"].iloc[0],
            frame.themes.iloc[0],
            frame.portion.iloc[0],
        )
        == (0, 0, 3, 0, False, 2 / 3),
        "主方案坐标错误",
    )
    table(out / "parameters.csv", frame)
    measures = []
    chain = []
    orders = []
    checks = []
    for year in roster.FIRST:
        first = b.stamp(str(year) + "0101") - 1
        r = batch(
            a,
            np.asarray(WEIGHTS),
            order,
            active,
            b.picks,
            b.sold,
            classes,
            b.opening,
            b.mark,
            first,
            b.size[1],
        )
        m = pd.DataFrame(r, columns=bank.DAILY)
        m[["n", "w"]] = m[["n", "w"]].astype(int)
        z = rolling.metrics(pd.concat([frame, m], axis=1)).assign(begin=year)
        measures.append(z)
        for i in np.unique(
            [
                0,
                1,
                *z.combined.nlargest(2).index,
                *np.random.default_rng(year).integers(len(z), size=5),
            ]
        ):
            row = frame.iloc[i]
            h, o = inspect(b, classes, order, active, row, first, b.size[1])
            require(
                np.allclose(
                    r[i],
                    rolling.stats(
                        h.nav.to_numpy(), h.n.to_numpy(), h.w.to_numpy(), 0, len(h)
                    ),
                    rtol=1e-10,
                    atol=1e-10,
                ),
                "复合净值不一致",
            )
            args = dict(begin=year, id=int(i))
            chain.append(h.assign(**args))
            orders.append(o.assign(**args))
            checks.append(dict(**args, days=len(h), records=len(o)))
        print(
            key, year, r[0].round(4), len(z), round(perf_counter() - tic, 1), flush=True
        )
    combined = pd.concat(measures, ignore_index=True)
    aligned = reference(combined, key)
    for p, v in [
        ("scores.parquet", combined),
        ("daily.parquet", pd.concat(chain, ignore_index=True)),
        ("orders.parquet", pd.concat(orders, ignore_index=True)),
        ("checked.csv", pd.DataFrame(checks)),
    ]:
        table(out / p, v)
    dump(
        out / "status.json",
        dict(
            paths=len(combined),
            audited=len(checks),
            matched=aligned,
            files={
                p.name: digest(p)
                for p in out.iterdir()
                if p.suffix in (".parquet", ".csv")
            },
        ),
    )
    print("matched", aligned, flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("keys", nargs="+")
    cli.add_argument("--brief", action="store_true")
    opts = cli.parse_args()
    init()
    for key in opts.keys:
        require(
            key in ("base", "expanded")
            or key
            in [
                f"{p}/{j}"
                for p in ("partial", "verified")
                for j in range(1, len(enriched.CASES))
            ],
            "未知策略目录",
        )
        with slots.assets(key) as b:
            evaluate(b, key, not opts.brief)
        del b


if __name__ == "__main__":
    main()
