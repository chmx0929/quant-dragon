"""独立复投、双空仓再分配、逐次等额与单独名次的对照。"""

from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit
from . import (
    bank,
    basket,
    committee_review as vr,
    continuity as ct,
    continuity_review as cr,
    guarded,
    period_bank as pb,
    regime_review as rr,
    rolling,
    shares,
    specific_backtest as sb,
    utility,
)
from .common import init, digest, dump, table
from ..settings import require

DIR = guarded.DIR / "drift"
WEIGHTS = (0.5, 0.3, 1 / 3, 0.35, 0.4, 0.45, 0.55, 0.6, 0.65, 2 / 3, 0.7)
BANDS = (0.05, 0.10, 0.15, 0.20, 0.25, 0.30)
CASH = (
    0.50,
    0.3,
    1 / 3,
    0.35,
    0.4,
    0.45,
    0.475,
    0.525,
    0.55,
    0.6,
    0.65,
    2 / 3,
    0.7,
    0.75,
    0.80,
    0.85,
    0.90,
    0.95,
)


@njit(cache=True)
def cash_curve(returns, occupied, proposed, ratio):
    # 收盘拟单先确定两个预约金额。只从下一交易日起看是否买到。
    size = len(occupied)
    wealth = np.ones(size)
    amount = np.zeros((size, 2))
    plan = np.zeros_like(amount)
    free = np.ones(size)
    protection = 1.0
    for d in range(size):
        if d > 0:
            free[d] = free[d - 1]
            sold = 0.0
            for slot in (0, 1):
                if occupied[d - 1, slot]:
                    update = amount[d - 1, slot] * returns[d, slot]
                    if occupied[d, slot]:
                        amount[d, slot] = update
                    else:
                        sold += update
                elif occupied[d, slot]:
                    budget = plan[d - 1, slot]
                    free[d] -= budget
                    protection = min(protection, budget)
                    amount[d, slot] = budget * returns[d, slot]
            if free[d] < -1.0e-12:
                raise ValueError("提前动用开盘卖款")
            free[d] += sold
            wealth[d] = free[d] + amount[d, 0] + amount[d, 1]
        bids = int(proposed[d, 0]) + int(proposed[d, 1])
        if bids:
            limit = min(free[d] / bids, ratio * wealth[d])
            for slot in (0, 1):
                if proposed[d, slot]:
                    plan[d, slot] = limit
    if protection <= 0.0:
        raise ValueError("有交易未获预约资金")
    return wealth, free, amount, plan


def independent(unit, held, bids, ratio):
    money = 1.0
    shares0 = np.zeros(2)
    check = []
    for i in range(len(unit)):
        value = shares0 * unit[i]
        liquid = ~held[i]
        money += value[liquid].sum()
        shares0[liquid] = 0.0
        nav = money + value[~liquid].sum()
        check.append(nav)
        if i + 1 == len(unit) or not bids[i].any():
            continue
        quota = min(ratio * nav, money / bids[i].sum())
        filled = bids[i] & held[i + 1]
        shares0[filled] = quota / unit[i, filled]
        money -= quota * filled.sum()
        require(money >= -1.0e-12, "现金预约超过可用额")
    return np.asarray(check)


@njit(cache=True)
def rebalance(returns, flat, bucket, weight, threshold):
    value = np.ones(len(flat))
    second = np.zeros(len(flat))
    a = weight
    b = 1.0 - a
    second[0] = b
    previous = bucket[0]
    changed = 0
    for i in range(1, len(flat)):
        a *= returns[i, 0]
        b *= returns[i, 1]
        value[i] = a + b
        if flat[i] and bucket[i] != previous and abs(a / (a + b) - weight) >= threshold:
            a = weight * value[i]
            b = (1.0 - weight) * value[i]
            previous = bucket[i]
            changed += 1
        second[i] = b / value[i]
    return value, second, changed


def prepare(daily, orders):
    dates = daily.day.to_numpy()
    capital = daily[["slot_0", "slot_1"]].to_numpy(float)
    require(
        np.all(capital > 0) and np.array_equal(capital[0], [1.0, 1.0]), "单仓出现清零"
    )
    filled = orders[orders.entry.ne("")]
    held, _ = shares.schedule(dates, filled, 2)
    bids = np.zeros_like(held)
    x = dates.searchsorted(orders.signal.to_numpy())
    y = orders.slot.to_numpy(int)
    bids[x, y] = True
    require(
        bids.sum() == len(orders)
        and not (bids & held).any()
        and not (held[1:] & ~held[:-1] & ~bids[:-1]).any(),
        "无效预约归属",
    )
    returns = np.vstack([np.ones(2), capital[1:] / capital[:-1]])
    require(
        np.allclose(
            returns[1:][~(held[:-1] | held[1:])], 1.0, atol=1.0e-10, rtol=1.0e-10
        ),
        "空仓期有收益",
    )
    return dates, capital, returns, held, bids


def records():
    for source in (rr.DIR, cr.DIR, vr.DIR, sb.DIR / "2", sb.DIR / "1"):
        key = "" if source.parent != sb.DIR else "复核" + source.name + "_"
        if not key:
            h = cr.read(source, "daily.parquet")
            o = cr.read(source, "orders.parquet")
        else:
            h = pd.read_parquet(source / "daily.parquet")
            o = pd.read_parquet(source / "orders.parquet")
        for (name, begin), z in h.groupby(["algo", "begin"]):
            if name == "v7203":
                continue
            trades = o[(o.algo == name) & (o.begin == begin)]
            yield key + name, begin, z, trades


def compare():
    tick = perf_counter()
    paths = []
    stats = []
    for algo, year, z, trades in records():
        dates, unit, returns, held, bids = prepare(z, trades)
        flat = ~held.any(axis=1)
        paid = trades[trades.exit.ne("")].net.to_numpy()

        def post(value, kind, rule, weight, **kwargs):
            summary = shares.path_stats(value, paid)
            require(
                summary["n"] == z.n.iat[-1] and summary["w"] == z.w.iat[-1],
                "胜负归属错位",
            )
            stats.append(
                dict(
                    algo=algo,
                    begin=year,
                    kind=kind,
                    rule=rule,
                    weight=weight,
                    **summary,
                    **kwargs,
                )
            )

        post(z.nav.to_numpy(), "原始", "原始", np.nan)
        for i, v in enumerate(CASH):
            nav, free, amount, plan = cash_curve(returns, held, bids, v)
            if i in (0, 1, len(CASH) - 1):
                require(
                    np.allclose(
                        nav,
                        independent(unit, held, bids, v),
                        atol=1.0e-10,
                        rtol=1.0e-10,
                    ),
                    "资金占用核算不符",
                )
            if not i:
                frame = z[["day", "n", "w"]].copy()
                frame = frame.assign(
                    algo=algo,
                    begin=year,
                    nav=nav,
                    free=free,
                    held0=amount[:, 0],
                    held1=amount[:, 1],
                    plan0=plan[:, 0],
                    plan1=plan[:, 1],
                    original=z.nav,
                )
                paths.append(frame)
            post(nav, "目标占比", "收盘限额", v)
        for cycle in shares.CYCLES:
            stamp = shares.periods(dates, cycle)
            for weight in WEIGHTS:
                nav, sec, changes = rebalance(returns, flat, stamp, weight, 0.0)
                if weight == 0.5 and year == 2022:
                    direct, num = shares.fractions(unit, flat, stamp, 0.5)
                    require(
                        changes == num
                        and np.allclose(
                            nav, direct.sum(axis=1), rtol=1.0e-10, atol=1.0e-10
                        ),
                        "重新分配不符",
                    )
                post(
                    nav,
                    "双空重分",
                    cycle,
                    weight,
                    last=sec[-1],
                    max_second=sec.max(),
                    min_second=sec.min(),
                    count=changes,
                )
        for band in BANDS:
            nav, sec, changes = rebalance(
                returns, flat, np.arange(len(unit)), 0.5, band
            )
            post(
                nav,
                "偏离带",
                "越界调回",
                band,
                last=sec[-1],
                max_second=sec.max(),
                min_second=sec.min(),
                count=changes,
            )
    result = pd.concat(paths, ignore_index=True)
    # 这组对照的全部成交相同，变化仅在名次。统一现金分配须消除这一差异。
    left = result[(result.algo == "r44232") & (result.begin == 2022)]
    right = result[(result.algo == "复核2_r44232") & (result.begin == 2022)]
    require(
        np.array_equal(left.day, right.day)
        and np.allclose(left.nav, right.nav, atol=1.0e-10, rtol=1.0e-10),
        "名次影响逐次等额结果",
    )
    table(DIR / "daily.parquet", result)
    table(DIR / "comparison.csv", pd.DataFrame(stats))
    print(len(stats), len(paths), round(perf_counter() - tick, 1), flush=True)


def pairs(b):
    with np.load(ct.DIR / "recent/schedule.npz") as raw:
        cfg = ct.layout()[3]
        for key, name in ((105, "c105"), (126, "s510"), (6406, "c6406")):
            x = cfg.loc[key]
            yield name, raw["order"][x.group], raw["enabled"][x.gate]
    config, order, active, _, _ = rr.params()
    for key in (44232, 44665, 44236, 5208):
        x = config.loc[key]
        yield "r" + str(key), order[x.group], active[x.gate]
    config, order, _, _ = vr.params()
    for key in (11424, 5889, 7200, 0):
        x = config.loc[key]
        yield "v" + str(key), order[x.group], np.ones_like(b.picks, bool)


def solo(b):
    topics = basket.contexts(b)
    trades = []
    histories = []
    outcome = []
    for name, order, flags in pairs(b):
        for rank in (0, 1):
            target = np.repeat(order[None, rank : rank + 1], 2, axis=1)
            for year in range(2022, 2027):
                start = max(0, b.stamp(str(year) + "0101") - 1)
                n = b.size[1]
                hold, c, w = ct.two(
                    target[0], flags, b.picks, b.sold, b.opening, b.mark, start, n, True
                )
                scores = rolling.stats(hold[0], c, w, 0, n - start)
                args = pd.Series(
                    dict(zip(bank.DAILY, scores, strict=True)), dtype=float
                )
                args["first"] = 1.0
                args["gate"] = 0
                args["group"] = 0
                h, o = ct.verify(b, target, flags[None, :, :], topics, args, start, n)
                stamp = dict(algo=name, begin=year, position=rank + 1)
                histories.append(h.assign(**stamp))
                if len(o):
                    trades.append(o.assign(**stamp))
                outcome.append(
                    dict(**stamp, **dict(zip(bank.DAILY, scores, strict=True)))
                )
    frame = pd.DataFrame(outcome)
    frame["win"] = frame.w / frame.n.replace(0, np.nan)
    table(DIR / "solo.csv", utility.annotate(frame))
    table(DIR / "solo_daily.parquet", pd.concat(histories, ignore_index=True))
    table(DIR / "solo_orders.parquet", pd.concat(trades, ignore_index=True))
    print("solo", len(frame), flush=True)


def main():
    init()
    compare()
    with pb.assets(False) as b:
        solo(b)
    dump(
        DIR / "audit.json",
        dict(
            files={
                name: digest(DIR / name)
                for name in (
                    "comparison.csv",
                    "daily.parquet",
                    "solo.csv",
                    "solo_orders.parquet",
                    "solo_daily.parquet",
                )
            }
        ),
    )


if __name__ == "__main__":
    main()
