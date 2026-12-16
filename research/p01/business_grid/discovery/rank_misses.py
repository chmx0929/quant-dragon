"""漏单、最有利交易消失和单主题依赖。在成交缺失后继续按历史信号逐日交易。"""

from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    bank,
    guarded,
    nested,
    omissions as om,
    period_bank as pb,
    rank_focus as rf,
    rank_train as tr,
    rolling,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = rf.DIR.parent / "misses"
NAMES = ("online", "s510", "r23400", "r8160", "auto1008", "auto0", "auto24", "auto504")
ROUNDS = 10000


@njit(cache=True, parallel=True)
def stress(route, full, picks, sold, op, mark, first, loss):
    x = np.empty((len(loss), 4))
    for i in prange(len(loss)):
        blocked = np.zeros(len(route), np.bool_)
        for u in range(len(loss[i])):
            d, j = loss[i, u]
            if d >= 0 and route[d] >= 0 and picks[route[d], d] == j:
                blocked[d] = True
        cash = nav = peak = 1.0
        draw = units = spent = 0.0
        pos = exit_day = -1
        count = w = 0
        for d in range(first, len(route)):
            if exit_day == d:
                sale = op[d, pos] * units
                cash += sale
                count += 1
                w += int(sale > spent * (1 + 1.0e-12))
                pos = exit_day = -1
            nav = cash + units * mark[d, pos] if pos >= 0 else cash
            peak = max(peak, nav)
            draw = max(draw, 1 - nav / peak)
            if pos >= 0 or d + 1 >= len(route) or blocked[d]:
                continue
            k = route[d]
            if k >= 0 and picks[k, d] >= 0 and sold[k, d] >= 0:
                pos = picks[k, d]
                exit_day = sold[k, d]
                spent = cash if full[d] else cash * 0.5
                cash -= spent
                units = spent / op[d + 1, pos]
        x[i, 0] = count
        x[i, 1] = w
        x[i, 2] = nav
        x[i, 3] = draw
    return x


def score(b, route, large, start, loss):
    measures = stress(route, large, b.picks, b.sold, b.opening, b.mark, start, loss)
    v = pd.DataFrame(measures, columns=bank.DAILY)
    v[["n", "w"]] = v[["n", "w"]].astype(int)
    v["win"] = v.w / v.n.replace(0, np.nan)
    return utility.annotate(v)


def records():
    live = guarded.DIR / "fixed"
    ticket = pd.read_parquet(live / "orders.parquet")
    data = ticket[ticket.algo == "online"].assign(
        quota=1.0, account_return=lambda x: x.net
    )
    orders = pd.read_parquet(nested.read(rf.DIR, "orders.parquet"))
    all0 = pd.concat([data, orders], ignore_index=True)
    reference = pd.read_csv(live / "controls.csv")
    actual = pd.read_csv(nested.read(rf.DIR, "comparison.csv"))
    return all0, utility.annotate(
        pd.concat([reference[reference.algo == "online"], actual], ignore_index=True)
    ).set_index(["algo", "begin"])


def checks(b, route, full, start, skip, metrics):
    options = np.unique(np.r_[0, metrics.combined.argmin(), metrics.combined.argmax()])
    for ix in options:
        q = route.copy()
        for t, j in skip[ix]:
            if t >= 0 and q[t] >= 0 and b.picks[q[t], t] == j:
                q[t] = -1
        stats = bank.summarize(
            tr.simulate(
                q[None],
                full[None],
                b.picks,
                b.sold,
                b.opening,
                b.mark,
                start,
                len(b.dates),
            )
        )
        require(
            np.allclose(
                stats[bank.DAILY].iloc[0],
                metrics[bank.DAILY].iloc[ix],
                rtol=1e-10,
                atol=1e-10,
            ),
            "漏单复算不一致",
        )
    return len(options)


def main():
    init()
    timer = perf_counter()
    recorded, base = records()
    _, order, portion = rf.build(False)
    trials = []
    random = []
    checked = 0
    with pb.assets(False) as b:
        control = rolling.control(b.a)
        for year in range(2022, 2027):
            start = max(0, b.stamp(str(year) + "0101") - 1)
            control_losses = {}
            for i, label in enumerate(NAMES):
                is_ref = label == "online"
                cfg = control if is_ref else b
                route = (
                    np.zeros(len(b.dates), np.int16)
                    if is_ref
                    else order[rf.NAMES.index(label)]
                )
                large = np.ones(len(b.dates), bool) if is_ref else portion
                closed = recorded[
                    (recorded.algo == label)
                    & (recorded.begin == year)
                    & recorded.exit.ne("")
                ].copy()
                closed["net"] = closed.account_return
                require(len(closed) == base.loc[(label, year), "n"], "交易数量不匹配")
                layout, skip = om.experiments(cfg, route[None], closed)
                values = score(cfg, route, large, start, skip)
                require(
                    np.allclose(
                        values[bank.DAILY].iloc[0],
                        base.loc[(label, year), bank.DAILY].to_numpy(float),
                        atol=1.0e-10,
                        rtol=1.0e-10,
                    ),
                    "基准有变",
                )
                checked += checks(cfg, route, large, start, skip, values)
                detail = pd.concat([layout, values], axis=1).assign(
                    algo=label, begin=year
                )
                trials.append(detail)
                rng = np.random.default_rng(om.SEED + year * 101 + i)
                failures = om.schedule(closed, b.a.begin, ROUNDS, rng)
                for size in om.SIZES:
                    z = score(cfg, route, large, start, failures[:, :size])
                    if is_ref:
                        control_losses[size] = z
                    checked += checks(cfg, route, large, start, failures[:, :size], z)
                    item = om.compare(
                        z, control_losses[size], base.loc[("online", year)]
                    )
                    random.append(dict(algo=label, begin=year, skip=size, **item))
            print(year, checked, round(perf_counter() - timer, 1), flush=True)
    out = pd.concat(trials, ignore_index=True)
    table(DIR / "cases.csv", out)
    table(DIR / "random.csv", pd.DataFrame(random))
    dump(
        DIR / "audit.json",
        dict(
            seed=om.SEED,
            random=len(random) * ROUNDS,
            individual=len(out),
            verified=checked,
            files={k: digest(DIR / k) for k in ("cases.csv", "random.csv")},
        ),
    )


if __name__ == "__main__":
    main()
