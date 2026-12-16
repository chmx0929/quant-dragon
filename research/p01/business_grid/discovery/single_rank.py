"""在全体双仓配置中单独重演每个名次，不能继承双仓避免重复下单的限制。"""

from time import perf_counter
import argparse
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    bank,
    basket,
    committee as cm,
    continuity as ct,
    guarded,
    nested,
    period_bank as pb,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = guarded.DIR / "single_rank"
NAMES = ("r44664", "r44232", "r44236", "r5208", "r0", "c105", "c6405", "s510")
REF = {"r44664": "r44665", "c6405": "c6406"}


@njit(cache=True, parallel=True)
def prepare(keys, order, flags, rank):
    length = order.shape[-1]
    output = np.full((len(keys), length), -1, np.int16)
    for i in prange(len(keys)):
        g, k = keys[i]
        for d in range(length):
            j = order[g, rank, d]
            if j >= 0 and flags[k, j, d]:
                output[i, d] = j
    return output


def schedules(early):
    q, order, flags, days, _ = cm.sources(early)
    extra = pd.read_csv(
        nested.read(nested.DIR / ("past" if early else "recent"), "pool.csv")
    )
    hold = extra[extra.keep][["kind", "id", "retain"]]
    q = q.merge(hold, how="left", on=["kind", "id"], validate="one_to_one")
    q["keep_slot"] = q.retain.eq(True)
    q = q.drop(columns=["retain"])
    q["plan"] = q.kind.str.lower() + q.id.astype(str)
    q = q.rename(columns={"id": "policy_id"})
    q["method"] = np.arange(len(q))
    require(
        q.plan.is_unique
        and q.plan.isin(NAMES).sum() == len(NAMES)
        and not q.loc[q.plan.isin(NAMES), "keep_slot"].any(),
        "重点名单错误",
    )
    return q, order, flags, days


def grids(q):
    return (
        pd.concat([q.assign(rank=i + 1) for i in range(2)], ignore_index=True)
        .rename_axis("id")
        .reset_index()
    )


def inspect(b, plan, actual, ids, start, stop):
    topics = basket.contexts(b)
    enabled = np.ones((1, *b.picks.shape), bool)
    trials = []
    daily = []
    for i in ids:
        row = actual.loc[i].copy()
        route = plan[int(row.method)]
        row["gate"] = 0
        row["group"] = 0
        row["first"] = 1.0
        h, o = ct.verify(
            b,
            np.repeat(route[None, None, :], 2, axis=1),
            enabled,
            topics,
            row,
            start,
            stop,
        )
        attributes = dict(
            id=i,
            position=int(row["rank"]),
            plan=row.plan,
            algo=row.plan + "_" + str(int(row["rank"])),
            begin=row.begin,
        )
        daily.append(h.assign(**attributes))
        if len(o):
            trials.append(o.assign(**attributes))
    return pd.concat(daily, ignore_index=True), pd.concat(trials, ignore_index=True)


def score(b, routes, start, stop):
    # 缩短内存峰值。各名次真实账户分别使用自身仓位。
    frames = []
    for i in range(0, len(routes), 4096):
        histories = bank.exposures(
            routes[i : i + 4096], b.picks, b.sold, b.opening, b.mark, start, stop
        )
        frames.append(bank.summarize(histories))
    return pd.concat(frames, ignore_index=True)


def evidence(frame):
    split = len(frame) // 2
    a = frame.iloc[:split].reset_index(drop=True)
    z = frame.iloc[split:].reset_index(drop=True)
    require(np.array_equal(a.plan, z.plan), "前后排名对照错位")
    rows = []
    for label, active in (
        ("全部", a.index >= 0),
        ("严格名次", ~a.keep_slot),
        ("保留序号", a.keep_slot),
        ("S", a.kind.eq("S")),
        ("R", a.kind.eq("R")),
        ("C", a.kind.eq("C") & ~a.keep_slot),
    ):
        for m in (0, 10, 30):
            use = active & a.n.gt(0) & z.n.gt(0) & a.n.ge(m) & z.n.ge(m)
            if not use.any():
                continue
            row = dict(
                begin=int(a.begin.iat[0]),
                label=label,
                minimum=m,
                both=int(use.sum()),
                possible=int(np.sum(active)),
            )
            for col in ("combined", "equity", "win", "dd"):
                diff = (z.loc[use, col] - a.loc[use, col]) * (-1 if col == "dd" else 1)
                row[col + "_first"] = a.loc[use, col].median()
                row[col + "_second"] = z.loc[use, col].median()
                row[col + "_better"] = float((diff > 1e-10).mean())
                row[col + "_equal"] = float((abs(diff) <= 1e-10).mean())
            rows.append(row)
    return pd.DataFrame(rows)


def run(early):
    tick = perf_counter()
    target = DIR / ("past" if early else "recent")
    q, order, flags, days = schedules(early)
    layout = grids(q)
    table(target / "layout.csv", layout)
    subjects = q[["group", "gate"]].to_numpy(np.int32)
    years = range(2018, 2022) if early else range(2022, 2027)
    samples = []
    history = []
    tickets = []
    records = []
    selected = []
    named = []
    with pb.assets(early) as b:
        require(np.array_equal(days, b.dates), "名次日历不符")
        for rank in range(2):
            routes = prepare(subjects, order, flags, rank)
            plan = layout[layout["rank"].eq(rank + 1)]
            saved = q[q.plan.isin(NAMES)]
            selected.extend(routes[saved.index])
            named.extend(saved.plan + "_" + str(rank + 1))
            for year in years:
                start = max(0, b.stamp(str(year) + "0101") - 1)
                perf = score(b, routes, start, len(days))
                frame = (
                    pd.concat([plan.reset_index(drop=True), perf], axis=1)
                    .set_index("id", drop=False)
                    .assign(begin=year)
                )
                ids = np.unique(
                    np.r_[
                        frame.index[frame.plan.isin(NAMES)],
                        frame.nlargest(4, "combined").index,
                        frame.sample(n=5, random_state=year + rank).index,
                    ]
                )
                h, o = inspect(b, routes, frame, ids, start, len(days))
                history.append(h)
                tickets.append(o)
                samples.append(frame)
                print(
                    rank + 1,
                    year,
                    len(perf),
                    len(ids),
                    round(perf_counter() - tick, 1),
                    flush=True,
                )
            del routes
    scores = pd.concat(samples, ignore_index=True)
    for _, sample in scores.groupby("begin"):
        records.append(evidence(sample))
    key = scores[scores.plan.isin(NAMES)].copy()
    if not early:
        prior = pd.read_csv(guarded.DIR / "drift/solo.csv").set_index(
            ["algo", "begin", "position"]
        )
        for row in key.to_dict("records"):
            name = REF.get(row["plan"], row["plan"])
            if (name, row["begin"], row["rank"]) not in prior.index:
                continue
            value = prior.loc[(name, row["begin"], row["rank"])]
            require(
                np.allclose(
                    [row[k] for k in bank.DAILY],
                    value[bank.DAILY],
                    rtol=1e-10,
                    atol=1e-10,
                ),
                "前期单仓结果错位",
            )
    table(target / "scores.parquet", scores)
    table(target / "comparison.csv", key)
    table(target / "summary.csv", pd.concat(records, ignore_index=True))
    table(target / "daily.parquet", pd.concat(history, ignore_index=True))
    table(target / "orders.parquet", pd.concat(tickets, ignore_index=True))
    np.savez_compressed(
        target / "sample.npz",
        days=days,
        order=np.stack(selected),
        names=np.asarray(named),
    )
    dump(
        target / "audit.json",
        dict(
            settings=len(layout),
            checked=len(history),
            files={
                v: digest(target / v)
                for v in (
                    "scores.parquet",
                    "comparison.csv",
                    "daily.parquet",
                    "orders.parquet",
                    "layout.csv",
                    "sample.npz",
                    "summary.csv",
                )
            },
        ),
    )
    print(len(scores), round(perf_counter() - tick, 1), flush=True)


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("--early", action="store_true")
    run(p.parse_args().early)


if __name__ == "__main__":
    main()
