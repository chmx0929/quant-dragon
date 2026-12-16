"""现金等权起步，逐位置复投。成交前的选股调度不接触卖出日或次日开盘价。"""

from itertools import product
import numpy as np
import pandas as pd
from numba import njit, prange
from ..settings import require
from . import (
    bank,
    cascade,
    handoff,
    utility,
    truncate,
    gate_pairs as gp,
    blend_grid as bg,
    gross,
)
from .common import init, table, dump, digest

ONE, MANY, ASSIGNED = range(3)
TYPES = ("每日一只", "空位均可", "各自固定")
BASE = dict(priority="14_30_259_567", annual=1, seats=2, kind=ONE, themes=False)


@njit(cache=True)
def decide(
    order, themes, style, members, busy, concepts, viable, today, category, cursor
):
    # 按收盘信息将不同股票分给空闲位置，不读下一日价格或能否卖出的信息。
    assigned = np.full(len(busy), -1, np.int16)
    names = busy.copy()
    classes = concepts.copy()
    for rule in order:
        if rule < 0:
            continue
        j = today[rule]
        if j < 0:
            continue
        concept = category[rule]
        used = False
        for pos in range(len(busy)):
            if names[pos] == j or (themes and concept >= 0 and classes[pos] == concept):
                used = True
                break
        if used:
            continue
        slot = -1
        for h in range(len(busy)):
            i = (cursor + h) % len(busy)
            if style == 2 and members[i] != rule:
                continue
            if names[i] < 0 and viable[i]:
                slot = i
                break
        if slot < 0:
            continue
        assigned[slot] = rule
        names[slot] = j
        classes[slot] = concept
        cursor = (slot + 1) % len(busy)
        if style == 0:
            break
    return assigned, cursor


@njit(cache=True)
def simulate(
    priority,
    members,
    nslots,
    style,
    themes,
    picks,
    categories,
    sold,
    opening,
    mark,
    first,
    stop,
):
    n = stop - first
    route = np.full((nslots, n), -1, np.int16)
    nav = np.zeros(n, np.float64)
    closed = np.zeros(n, np.int16)
    wins = np.zeros(n, np.int16)
    j = np.full(nslots, -1, np.int32)
    k = np.full(nslots, -1, np.int32)
    exit_day = np.full(nslots, -1, np.int32)
    account = np.ones(nslots, np.float64)
    units = np.zeros(nslots, np.float64)
    total = won = cursor = 0
    for t in range(first, stop):
        q = t - first
        wealth = 0.0
        for i in range(nslots):
            if q:
                decision = route[i, q - 1]
                if decision >= 0 and sold[decision, t - 1] >= 0:
                    j[i] = picks[decision, t - 1]
                    k[i] = categories[decision, t - 1]
                    exit_day[i] = sold[decision, t - 1]
                    units[i] = account[i] / opening[t, j[i]]
            if exit_day[i] == t:
                value = units[i] * opening[t, j[i]]
                won += int(value > account[i] * (1.0 + 1.0e-12))
                total += 1
                account[i] = value
                exit_day[i] = -1
                j[i] = k[i] = -1
            if j[i] >= 0:
                wealth += units[i] * mark[t, j[i]]
            else:
                wealth += account[i]
        nav[q] = wealth / nslots
        closed[q], wins[q] = total, won
        reservation, cursor = decide(
            priority[t],
            themes,
            style,
            members,
            j,
            k,
            account > 0,
            picks[:, t],
            categories[:, t],
            cursor,
        )
        route[:, q] = reservation
    return nav, closed, wins, route


@njit(cache=True, parallel=True)
def batch(order, members, design, picks, categories, sold, opening, mark, first, stop):
    n = len(design)
    nav = np.empty((n, stop - first), np.float64)
    closed = np.empty((n, stop - first), np.int16)
    wins = np.empty_like(closed)
    for i in prange(n):
        key, slots, style, themes = design[i]
        v, c, w, _ = simulate(
            order[key],
            members[key],
            slots,
            style,
            themes,
            picks,
            categories,
            sold,
            opening,
            mark,
            first,
            stop,
        )
        nav[i], closed[i], wins[i] = v, c, w
    return nav, closed, wins


def layout(b):
    orders, _ = handoff.make(b)
    req = pd.read_csv(cascade.root() / "plan.csv", dtype={"first": str, "last": str})
    years = req[req.config.eq(447)]
    n = len(b.dates)
    schedule = np.full((len(orders), n, 4), -1, np.int16)
    members = np.full((len(orders), 4), -1, np.int16)
    configs = []
    for row in orders.itertuples():
        key = row.Index
        family = [int(c) for c in row.priority.split("_")]
        members[key, : len(family)] = sorted(family)
        if not row.annual:
            schedule[key, :, : len(family)] = family
        else:
            for item in years.itertuples():
                start = b.stamp(item.first)
                end = b.stamp(item.last) + 1
                rank = [int(c) for c in item.group.split() if int(c) in family]
                schedule[key, start:end, : len(rank)] = rank
        for slots, style, theme in product(range(1, 5), range(3), (False, True)):
            if slots == 1 and (style != ONE or theme):
                continue
            if style == ASSIGNED and slots != len(family):
                continue
            configs.append(
                dict(
                    key=key,
                    priority=row.priority,
                    annual=row.annual,
                    seats=slots,
                    kind=style,
                    allocation=TYPES[style],
                    themes=theme,
                )
            )
    require((schedule[:, :, 0] >= 0).all(), "年度顺序有空档")
    return pd.DataFrame(configs), np.ascontiguousarray(schedule), members


def contexts(b):
    cols = np.take_along_axis(
        b.tags.theme[b.a.begin : b.a.stop].T, b.picks.astype(int).clip(min=0), axis=0
    )
    values = np.where(b.picks >= 0, cols, -1).astype(np.int16)
    require(((values >= 0) == (b.picks >= 0)).all(), "有买点缺少概念")
    return values


def run_all(b, design, classes, start=0, stop=None):
    frame, order, member = design
    end = stop or b.size[1]
    cfg = frame[["key", "seats", "kind", "themes"]].to_numpy(np.int32)
    return batch(
        order, member, cfg, b.picks, classes, b.sold, b.opening, b.mark, start, end
    )


def unit(b, design, classes, key, start=0, stop=None):
    frame, order, member = design
    p = frame.iloc[key]
    end = stop or b.size[1]
    return simulate(
        order[p.key],
        member[p.key],
        int(p.seats),
        int(p.kind),
        bool(p.themes),
        b.picks,
        classes,
        b.sold,
        b.opening,
        b.mark,
        start,
        end,
    )


def verify(b, design, classes, key, start, stop, out=None):
    nav, n, w, route = unit(b, design, classes, key, start, stop)
    data = []
    orders = []
    operations = np.zeros((len(nav), len(route)), np.int16)
    states = np.full(operations.shape, -1, np.int32)
    names = states.copy()
    for i, steps in enumerate(route):
        full = np.full(b.size[1], -1, np.int16)
        full[start:stop] = steps
        daily, q = b.recheck(full, start, stop, True)
        require(np.array_equal(daily.bids, steps >= 0), "已持仓收到新拟单")
        data.append(daily.nav.to_numpy())
        if len(q):
            orders.append(q.assign(slot=i))
            for t in q.itertuples():
                pos = b.stamp(t.signal) - start
                operations[pos, i] = t.expert + 1
                end = (
                    (b.stamp(t.exit) - start if t.exit else len(nav))
                    if t.entry
                    else pos + 1
                )
                states[pos:end, i] = int(t.j)
                names[pos:end, i] = int(t.k)
    q = pd.concat(orders, ignore_index=True) if orders else pd.DataFrame()
    sets = [states, names] if design[0].iloc[key].themes else [states]
    for rows in sets:
        for i in range(len(route)):
            require(
                not (
                    (rows[:, i, None] == rows[:, i + 1 :]) & (rows[:, i, None] >= 0)
                ).any(),
                "同一时间重复持有或拟单",
            )
    require(
        np.allclose(nav, np.mean(data, axis=0), atol=1.0e-11, rtol=1.0e-11),
        "合并逐日收益不一致",
    )
    if len(q):
        ready = q[q.exit.ne("")]
        require((ready.entry < ready.exit).all(), "多持仓 T+1 违反")
        stamp = pd.Index(b.dates[start:stop])
        counts = ready.groupby("exit").size().reindex(stamp, fill_value=0).cumsum()
        hits = (
            ready.net.gt(0)
            .groupby(ready.exit)
            .sum()
            .reindex(stamp, fill_value=0)
            .cumsum()
        )
        require(
            np.array_equal(n, counts) and np.array_equal(w, hits),
            "胜率重复计数或日期错误",
        )
    if out is not None:
        table(out / "orders.parquet", q)
        table(
            out / "daily.parquet",
            pd.DataFrame(dict(day=b.dates[start:stop], nav=nav, n=n, w=w)),
        )
    return q


def target(frame, **settings):
    us = np.ones(len(frame), bool)
    for k, v0 in settings.items():
        us &= frame[k].eq(v0).to_numpy()
    require(us.sum() == 1, "找不到指定的持仓安排")
    return int(np.argmax(us))


def summary(b, d, classes, folder, check_all=False):
    years, cuts = gp.periods(b)
    desc = d[0].rename_axis("id").reset_index()
    table(folder / "configs.csv", desc)
    origin = run_all(b, d, classes)
    history = bank.summarize(origin)
    parent = pd.read_csv(
        gross.DIR / "handoff/results.csv", float_precision="round_trip"
    )
    primary = target(d[0], **BASE)
    records = []
    check = []
    chosen = []
    todo = {(primary, 0)}
    for end, year in zip(cuts, years, strict=True):
        fit = bank.summarize(origin, 0, int(end))
        if end < len(b.dates):
            short = truncate.truncate(b, int(end))
            clipped = (d[0], d[1][:, :end].copy(), d[2])
            values = run_all(short, clipped, classes[:, :end].copy())
            for path, series in zip(values, origin, strict=True):
                require(
                    np.allclose(path, series[:, :end], rtol=1.0e-12, atol=1.0e-12),
                    "截短未来数据改变多持仓轨迹",
                )
            check.append(
                dict(
                    year=int(year),
                    end=short.dates[-1],
                    plans=len(fit),
                    days=int(end),
                    leader=int(fit.combined.idxmax()),
                )
            )
            left = int(end) - 1
            val = bank.summarize(run_all(b, d, classes, start=left))
            for objective in utility.CHOICES:
                for group, scope in (
                    ("所有", np.ones(len(desc), bool)),
                    ("多持仓", desc.seats > 1),
                ):
                    winner = int(fit.loc[scope, objective].idxmax())
                    todo.add((winner, left))
                    row = val.iloc[winner]
                    chosen.append(
                        dict(
                            through=year,
                            begin=int(year) + 1,
                            objective=objective,
                            group=group,
                            id=winner,
                            n=int(row.n),
                            w=int(row.w),
                            win=row.win,
                            equity=row.equity,
                            dd=row.dd,
                            combined=row.combined,
                        )
                    )
        start = 0 if year == years[0] else b.stamp(str(year) + "0101") - 1
        reset = (
            history
            if not start
            else bank.summarize(run_all(b, d, classes, start=start))
        )
        single = parent[parent.begin.eq(year)].sort_values("id")
        anchor = desc[desc.seats.eq(1)]
        fields = ["n", "w", "equity", "dd", "win"]
        require(
            np.array_equal(anchor.key, single.id)
            and np.allclose(
                single[fields],
                reset.loc[anchor.index, fields],
                rtol=1.0e-11,
                atol=1.0e-11,
                equal_nan=True,
            ),
            "单仓退化与原结果不同",
        )
        for slots in range(1, 5):
            ids = desc.seats.eq(slots)
            for objective in utility.CHOICES:
                todo.add((int(reset.loc[ids, objective].idxmax()), start))
        todo.add((primary, start))
        records.append(desc.join(reset).assign(begin=int(year)))
        print(
            "basket",
            year,
            "checked",
            len(reset),
            "primary",
            reset.loc[primary, fields].round(4).to_dict(),
            flush=True,
        )
    table(folder / "ranking.csv", pd.DataFrame(chosen))
    table(folder / "prefix.csv", pd.DataFrame(check))
    results = pd.concat(records, ignore_index=True)
    table(folder / "results.csv", results)
    np.savez_compressed(folder / "account.npz", nav=origin[0], n=origin[1], w=origin[2])
    for t in d[0][d[0].annual.eq(1) & d[0].priority.eq(BASE["priority"])].index:
        todo.update({(int(t), 0), (int(t), b.stamp("20250101") - 1)})
    if check_all:
        todo.update((t, 0) for t in range(len(desc)))
    primary_set = {primary}
    primary_set.update(
        int(q["id"])
        for q in chosen
        if q["objective"] == "combined" and q["begin"] == 2025
    )
    saved = []
    for checked, (key, start) in enumerate(sorted(todo), 1):
        target_dir = (
            folder / "examples" / f"{key}_{b.dates[start]}"
            if key in primary_set and (start == 0 or start == b.stamp("20250101") - 1)
            else None
        )
        sample = verify(b, d, classes, key, start, b.size[1], target_dir)
        saved.append(
            dict(
                id=key,
                start=b.dates[start],
                plans=len(sample),
                slots=int(desc.seats.iat[key]),
                saved=target_dir is not None,
            )
        )
        if checked % 100 == 0:
            print("rechecked", checked, len(todo), flush=True)
    table(folder / "independent.csv", pd.DataFrame(saved))
    dump(
        folder / "status.json",
        dict(
            primary=primary,
            configs=len(desc),
            rechecks=len(todo),
            files={
                path: digest(folder / path)
                for path in (
                    "results.csv",
                    "ranking.csv",
                    "account.npz",
                    "prefix.csv",
                    "independent.csv",
                )
            },
        ),
    )
    print("verified", len(todo), flush=True)


def main():
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--full", action="store_true")
    args = p.parse_args()
    init()
    with bg.active("lagged"):
        b = bank.restore("technical")
        plan = layout(b)
        summary(b, plan, contexts(b), gross.DIR / "basket", args.full)


if __name__ == "__main__":
    main()
