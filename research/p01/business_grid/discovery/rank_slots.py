"""在每次已完成的重选之后，按名次映射各子账户。仓位始终沿用入场卖点。"""

import argparse
from contextlib import contextmanager


import json
from time import perf_counter

import pandas as pd
import numpy as np
from numba import njit, prange

from . import (
    bank,
    basket,
    blend_grid as bg,
    enriched,
    menu_cases,
    rolling,
    roster,
    truncate,
)
from .common import init, table, dump, digest
from ..settings import require


def designs():
    rows = []
    for seats in (2, 3):
        for kind in (basket.ASSIGNED, basket.ONE, basket.MANY):
            for width in (
                (seats,)
                if kind == basket.ASSIGNED
                else [w for w in (2, 3, 5) if w >= seats]
            ):
                for flag in (False, True):
                    rows.append(dict(seats=seats, width=width, kind=kind, themes=flag))
    rows.append(dict(seats=1, width=3, kind=basket.ONE, themes=False))
    return pd.DataFrame(rows)


@njit(cache=True)
def views(order, enabled, picks, sold, topics):
    width, n = order.shape
    chosen = np.full_like(order, -1)
    sales = np.full_like(order, -1)
    keys = np.full_like(order, -1)
    rank = np.empty((n, width), np.int16)
    for j in range(width):
        for t in range(n):
            rank[t, j] = j
            r = order[j, t]
            if r < 0 or not enabled[r, t]:
                continue
            chosen[j, t] = picks[r, t]
            sales[j, t] = sold[r, t]
            keys[j, t] = topics[r, t]
    return rank, chosen, sales, keys


@njit(parallel=True, cache=True)
def batch(groups, cfg, orders, enabled, picks, sold, topics, opening, mark, first, end):
    out = np.empty((len(groups), len(cfg), 4), np.float64)
    for h in prange(len(groups)):
        group, g = groups[h]
        rank, chosen, sales, keys = views(
            orders[group], enabled[g], picks, sold, topics
        )
        for j in range(len(cfg)):
            seats, width, kind, themes = cfg[j]
            nav, n, w, _ = basket.simulate(
                rank[:, :width],
                rank[0],
                seats,
                kind,
                bool(themes),
                chosen,
                keys,
                sales,
                opening,
                mark,
                first,
                end,
            )
            out[h, j, 0], out[h, j, 1], out[h, j, 2], out[h, j, 3] = rolling.stats(
                nav, n, w, 0, len(nav)
            )
    return out


def replay(b, order, active, topics, cfg, start, stop):
    rank, picks, sold, theme = views(order, active, b.picks, b.sold, topics)
    v, c, h, raw = basket.simulate(
        rank[:, : cfg.width],
        rank[0],
        int(cfg.seats),
        int(cfg.kind),
        bool(cfg.themes),
        picks,
        theme,
        sold,
        b.opening,
        b.mark,
        start,
        stop,
    )
    route = np.full_like(raw, -1)
    for i in range(len(raw)):
        at = np.flatnonzero(raw[i] >= 0)
        route[i, at] = order[raw[i, at], start + at]
        require((route[i, at] >= 0).all(), "空席位意外提案")
    return v, c, h, route


def verify(b, order, active, topics, cfg, start, stop):
    nav, c, h, route = replay(b, order, active, topics, cfg, start, stop)
    daily = pd.DataFrame(dict(day=b.dates[start:stop], nav=nav, n=c, w=h))
    names = np.full((stop - start, len(route)), -1, np.int32)
    themes = names.copy()
    focus = []
    for i, partial in enumerate(route):
        decisions = np.full(b.size[1], -1, np.int16)
        decisions[start:stop] = partial
        history, tickets = b.recheck(decisions, start, stop, True)
        require(
            np.array_equal(history.bids, (partial >= 0).astype(int)), "持仓中额外下单"
        )
        daily["slot_" + str(i)] = history.nav.to_numpy()
        if len(tickets):
            focus.append(tickets.assign(slot=i))
            for m in tickets.itertuples():
                t = b.stamp(m.signal)
                end = (b.stamp(m.exit) if m.exit else stop) if m.entry else t + 1
                names[t - start : end - start, i] = int(m.j)
                themes[t - start : end - start, i] = int(m.k)
                require(
                    m.expert in order[: cfg.width, t] and active[m.expert, t],
                    "未被选中的规则拟单",
                )
                if cfg.kind == basket.ASSIGNED:
                    require(m.expert == order[i, t], "名次错位")
                if m.entry:
                    require(
                        b.stamp(m.entry) == t + 1 and (not m.exit or m.exit > m.entry),
                        "成交时点错误",
                    )
    tx = pd.concat(focus, ignore_index=True) if focus else pd.DataFrame()
    for x in [names, themes] if cfg.themes else [names]:
        for k in range(1, len(route)):
            require(
                not ((x[:, k, None] == x[:, :k]) & (x[:, k, None] >= 0)).any(),
                "重复股票或概念",
            )
    v = daily.filter(regex="^slot_").mean(axis=1)
    require(
        np.allclose(v, nav, rtol=1e-11, atol=1e-10), "合成净值与各账户独立重演不一致"
    )
    if len(tx):
        closed = tx[tx.exit.ne("")]
        n0 = closed.groupby("exit").size().reindex(daily.day, fill_value=0).cumsum()
        w0 = (
            closed.net.gt(0)
            .groupby(closed.exit)
            .sum()
            .reindex(daily.day, fill_value=0)
            .cumsum()
        )
        require(np.array_equal(n0, c) and np.array_equal(w0, h), "平仓或盈利笔数变化")
    return daily, tx


def source(key):
    return roster.directory() / key


def root(key):
    return roster.directory() / "slots" / key


@contextmanager
def assets(key):
    with bg.active("lagged"):
        b = bank.restore("menu" if key == "expanded" else "technical")
        if key in ("base", "expanded"):
            yield b
        else:
            prefix, stage = key.split("/")
            path = source(key) / "execution.npz"
            info = json.loads((source(key) / "audit.json").read_bytes())
            require(digest(path) == info["files"][path.name], "风险提案变化")
            label, (x, y) = next(
                z
                for z in enriched.exclusions(b.a, prefix)
                if z[0] == enriched.CASES[int(stage)]
            )
            with np.load(path) as src:
                pp = src["picks"]
                q = src["sold"]
            with menu_cases.rebuilt(b, pp, x, y) as current:
                require(np.array_equal(current.sold, q), "卖点差异 " + label)
                yield current


def load(path):
    info = json.loads((path / "audit.json").read_bytes())
    for file in ("calendar.npz", "config.csv", "scores.csv"):
        require(digest(path / file) == info["files"][file], "切换清单变化")
    with np.load(path / "calendar.npz") as data:
        order, enabled = data["order"], data["enabled"]
    configs = pd.read_csv(path / "config.csv")
    return order, enabled, configs


def simulate(b, key, check):
    start = perf_counter()
    out = root(key)
    folder = source(key)
    order, enabled, configs = load(folder)
    desc = configs[configs.width == 3].reset_index(drop=True).drop(columns="width")
    cases = designs()
    sample = desc.merge(cases, how="cross")
    sample["id"] = np.arange(len(sample))
    table(out / "layout.csv", sample)
    groups = desc[["group", "gate"]].to_numpy(np.int32)
    tests = cases.to_numpy(np.int32)
    topics = basket.contexts(b)
    primary = sample.index[
        (sample.group == 0)
        & (sample.kind == basket.ASSIGNED)
        & (sample.gate < 2)
        & ~sample.themes
    ]
    base = pd.read_csv(folder / "scores.csv")
    base = base[base.method.eq("定期重选")]
    events = []
    curves = []
    stats = []
    audited = []
    for year in roster.FIRST:
        first = b.stamp(str(year) + "0101") - 1
        results = batch(
            groups,
            tests,
            order,
            enabled,
            b.picks,
            b.sold,
            topics,
            b.opening,
            b.mark,
            first,
            b.size[1],
        ).reshape((-1, 4))
        frame = pd.DataFrame(results, columns=bank.DAILY)
        frame[["n", "w"]] = frame[["n", "w"]].astype(int)
        one = sample[sample.seats == 1]
        control = (
            base[base.begin == year].set_index("config").loc[one.config, bank.DAILY]
        )
        require(
            np.allclose(results[one.id], control, atol=1e-10, rtol=1e-10),
            "切换单仓与独立路径有别",
        )
        z = rolling.metrics(pd.concat([sample, frame], axis=1)).assign(begin=year)
        stats.append(z)
        selections = list(primary)
        if check:
            selections.extend(
                [
                    *z.combined.nlargest(2).index,
                    *np.random.default_rng(year + 731).integers(len(sample), size=8),
                ]
            )
        for i in np.unique(selections):
            k = sample.loc[i]
            choice = order[k.group]
            valid = enabled[k.gate]
            nav, tx = verify(b, choice, valid, topics, k, first, b.size[1])
            info = dict(begin=year, id=int(i))
            curves.append(nav.assign(**info))
            if len(tx):
                events.append(tx.assign(**info))
            for end in (first + 173, b.size[1] - 3):
                shrunk = truncate.truncate(b, end)
                v, n, w, _ = replay(
                    shrunk,
                    choice[:, :end],
                    valid[:, :end],
                    topics[:, :end],
                    k,
                    first,
                    end,
                )
                require(
                    np.array_equal(nav.nav.iloc[: len(v)], v)
                    and np.array_equal(nav.n.iloc[: len(v)], n)
                    and np.array_equal(nav.w.iloc[: len(v)], w),
                    "截短行情后组合净值变化",
                )
            require(
                np.allclose(
                    rolling.stats(
                        nav.nav.to_numpy(),
                        nav.n.to_numpy(),
                        nav.w.to_numpy(),
                        0,
                        len(nav),
                    ),
                    results[i],
                    atol=1e-10,
                    rtol=1e-10,
                ),
                "快慢引擎差异",
            )
            audited.append(dict(**info, rows=len(nav), orders=len(tx)))
        print(
            key,
            year,
            results[0].round(5),
            len(audited),
            round(perf_counter() - start, 1),
            flush=True,
        )
    table(out / "scores.parquet", pd.concat(stats, ignore_index=True))
    table(out / "daily.parquet", pd.concat(curves, ignore_index=True))
    table(out / "orders.parquet", pd.concat(events, ignore_index=True))
    table(out / "verified.csv", pd.DataFrame(audited))
    dump(
        out / "audit.json",
        dict(
            designs=len(cases),
            base=len(desc),
            full=len(audited),
            prefix=2 * len(audited),
            paths=len(sample) * len(stats),
            files={
                p.name: digest(p)
                for p in out.iterdir()
                if p.suffix in (".csv", ".parquet")
            },
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("keys", nargs="+")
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
        with assets(key) as b:
            simulate(b, key, key == "base")
        del b


if __name__ == "__main__":
    main()
