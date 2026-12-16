"""在相同连续月份上比较单仓和线上账户，保留全部已测参数的同时误差。"""

import argparse
import json
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    bank,
    committee_stress,
    guarded,
    monthly_uncertainty as mu,
    multiplicity as mp,
    nested,
    rank_choose as ch,
    rank_exposure as exp,
    rank_focus as rf,
    rank_full as fu,
    rank_nearby as near,
    rank_proof as rp,
    rank_records as rec,
    rank_switch as rs,
    rank_train as tr,
)
from .common import digest, dump, init, table
from ..settings import require

DIR = rf.DIR.parent / "uncertainty"
BATCH = 512
ROUNDS = 10000


def original(year, directory=rf.DIR, names=rf.NAMES):
    root = guarded.DIR / "fixed"
    h = pd.read_parquet(root / "accounts.parquet", filters=[("begin", "=", year)])
    o = pd.read_parquet(root / "orders.parquet", filters=[("begin", "=", year)])
    require(
        h.algo.eq("online").all() and o.algo.eq("online").all() and h.day.is_unique,
        "线上日历异常",
    )
    data = [tuple(x[0] for x in mp.basic(h, o))]
    scores = pd.read_parquet(
        nested.read(directory, "daily.parquet"), filters=[("begin", "=", year)]
    )
    for key in names:
        z = scores.loc[scores.algo.eq(key)]
        require(np.array_equal(h.day, z.day), "候选日历错位")
        data.append(tuple(z[k].to_numpy() for k in ("nav", "n", "w")))
    full = tuple(np.stack(a) for a in zip(*data, strict=True))
    cut = int(h.day.iat[0][:4] < str(year))
    if cut:
        require((full[0][:, 0] == 1).all() and (full[1][:, 0] == 0).all(), "非空起算")
    return (
        h.iloc[cut:].reset_index(drop=True),
        tuple(np.ascontiguousarray(a[:, cut:]) for a in full),
        cut,
    )


@njit(parallel=True)
def weight_paths(ratios, owner, nav):
    out = np.empty((len(ratios), len(nav)))
    for i in prange(len(out)):
        prev = value = 1.0
        for t in range(len(nav)):
            sig = owner[t]
            if sig >= 0:
                if sig == t - 1:
                    prev = value
                value = prev * (1.0 + ratios[i, sig] * (nav[t] / nav[sig] - 1))
            out[i, t] = value
    return out


def scores(root, name="scores.parquet"):
    columns = ["begin", *bank.DAILY, "combined"]
    return pd.read_parquet(nested.read(root, name), columns=columns)


def inputs():
    q, source = rec.source(False)
    params = fu.active(q, source, rp.clock())
    require(params[3] == 0 and len(q) == 39528, "跨段预热不符")
    days = source["days"]
    train, auto, high = ch.actual()
    switch = rs.DIR / "recent"
    with np.load(nested.read(switch, "schedule.npz")) as z:
        require(np.array_equal(days, z["days"]) and int(z["first"]) == 0, "开关错位")
        routes = z["order"]
    neighbor = near.DIR / "recent"
    times, methods, offset = rs.dates(False)
    with np.load(nested.read(neighbor, "masks.npz")) as z:
        require(
            np.array_equal(days, z["dates"])
            and np.array_equal(times, days)
            and offset == 0,
            "扰动日历错位",
        )
        rank, large = (
            np.unpackbits(z[k], axis=1, count=len(days)).astype(bool)
            for k in ("ranks", "full")
        )
    exposure = exp.DIR / "recent"
    with np.load(nested.read(exposure, "quotas.npz")) as z:
        require(
            np.array_equal(days, z["day"]) and np.array_equal(days, train),
            "比例日历错误",
        )
        quotas = z["values"]
    require(np.all(quotas > 0) and np.all(quotas <= 1), "仓位越界")
    allstats = scores(fu.DIR, "population.parquet")
    trained = pd.read_csv(nested.read(tr.DIR / "review", "performance.csv"))
    return dict(
        days=days,
        params=params,
        auto=(auto, high, trained),
        routes=routes,
        nearby=(methods, rank, large),
        quotas=quotas,
        frames=dict(
            rules=allstats,
            switch=scores(switch),
            nearby=scores(neighbor),
            quota=pd.read_parquet(nested.read(exposure, "scores.parquet")),
        ),
        orders=pd.read_parquet(nested.read(switch, "orders.parquet")),
        history=pd.read_parquet(nested.read(switch, "daily.parquet")),
    )


def chunks(start, n):
    for i in range(0, n, BATCH):
        yield slice(start + i, start + min(i + BATCH, n))


def runs(x, year, start):
    (a, b), mask, high, _, stop, info = x["params"]

    def frame(f):
        return f[f.begin == year].reset_index(drop=True)

    z = {k: frame(v) for k, v in x["frames"].items()}
    for j in range(len(mask)):
        for sl in chunks(0, len(a)):
            path = np.where(mask[j], b[sl], a[sl])
            full = np.broadcast_to(high[j], path.shape)
            raw = tr.simulate(path, full, *info, start, stop)
            yield (
                "rules",
                j * len(a) + sl.start,
                raw,
                z["rules"].iloc[j * len(a) + sl.start : j * len(a) + sl.stop],
            )
    paths, large, ref = x["auto"]
    ref = frame(ref).sort_values("model")
    for sl in chunks(0, len(ref)):
        ix = ref.model.to_numpy()[sl]
        yield (
            "auto",
            sl.start,
            tr.simulate(paths[ix], large[ix], *info, start, stop),
            ref.iloc[sl],
        )
    routes = x["routes"]
    for sl in chunks(0, len(routes)):
        path = routes[sl]
        yield (
            "switch",
            sl.start,
            tr.simulate(path, np.ones(path.shape, bool), *info, start, stop),
            z["switch"].iloc[sl],
        )
    methods, rank, large = x["nearby"]
    for sl in chunks(0, len(z["nearby"])):
        i = np.arange(sl.start, sl.stop)
        m = i % len(methods)
        part = i // len(methods)
        path = np.where(rank[part], methods[m, 1], methods[m, 0])
        yield (
            "nearby",
            sl.start,
            tr.simulate(path, large[part], *info, start, stop),
            z["nearby"].iloc[sl],
        )
    orders = frame(x["orders"])
    h = frame(x["history"])
    for i in range(len(rs.BASE)):
        daily = h[h.id == i]
        require(np.array_equal(daily.day, x["days"][start:]), "空仓起始日不同")
        owner = exp.schedule(daily, orders[orders.id == i])
        ref = z["quota"].loc[z["quota"].id.eq(i)].sort_values("scheme")
        for sl in chunks(0, len(x["quotas"])):
            path = weight_paths(x["quotas"][sl, start:], owner, daily.nav.to_numpy())
            raw = (
                path,
                *(
                    np.broadcast_to(daily[k].to_numpy(np.int16), path.shape)
                    for k in ("n", "w")
                ),
            )
            yield "quota", i * len(x["quotas"]) + sl.start, raw, ref.iloc[sl]


def execute(year, calendar, data, cut, names, iterator, dest, rounds, expected):
    tic = perf_counter()
    dest.mkdir(exist_ok=True, parents=True)
    trials = [mu.Correction(year, s, rounds, calendar, data, names) for s in mu.SPANS]
    table(
        dest / "paired.csv", pd.concat([a.summary for a in trials], ignore_index=True)
    )
    seen = {}
    records = []
    counter = {}
    for group, offset, raw, verify in iterator:
        actual = tuple(np.ascontiguousarray(v[:, cut:]) for v in raw)
        result = bank.summarize(actual)
        cols = [*bank.DAILY, "combined"]
        require(
            len(verify) == len(result)
            and np.allclose(verify[cols], result[cols], rtol=1e-10, atol=1e-10),
            f"{group} {year} {offset} 重演变化",
        )
        require(offset == counter.get(group, 0), "序列不连续")
        if offset == 0:
            print(
                year,
                group,
                len(records),
                len(seen),
                round(perf_counter() - tic, 1),
                flush=True,
            )
        counter[group] = offset + len(verify)
        selected = []
        valid = (result.n.to_numpy() > 0) & (result.equity.to_numpy() > 0)
        values = result.combined.to_numpy()
        for i in range(len(verify)):
            key = mu.fingerprint(actual, i)
            if valid[i] and key not in seen:
                seen[key] = len(records)
                selected.append(i)
            records.append((group, offset + i, seen.get(key, -1), values[i]))
        if selected:
            batch = tuple(v[selected] for v in actual)
            for trial in trials:
                trial.add(batch, values[selected])
    require(len(records) == expected and len(seen) > 0, "检验组合数量错误")
    info = pd.DataFrame(records, columns=["family", "id", "representative", "combined"])
    table(dest / "tested.parquet", info)
    for trial in trials:
        trial.best = info.combined.max()
        require(trial.total == len(seen), "去重错误")
    table(
        dest / "multiple.csv",
        pd.concat([a.finish(dest, len(info)) for a in trials], ignore_index=True),
    )
    dump(
        dest / "audit.json",
        dict(
            full=True,
            rounds=rounds,
            seed=mu.SEED,
            scheduled=len(info),
            distinct=len(seen),
            groups=counter,
            files={
                f.name: digest(f)
                for f in dest.iterdir()
                if f.suffix in (".npz", ".csv", ".parquet")
            },
        ),
    )
    print(
        "done", year, len(info), len(seen), round(perf_counter() - tic, 2), flush=True
    )


def joint(extra=(), dest=DIR):
    sources = [
        ("S", guarded.DIR / "uncertainty", 90720),
        ("C", guarded.DIR / "continuity/uncertainty", 90720),
        ("R", guarded.DIR / "regime/uncertainty", 46800),
        ("V", committee_stress.DIR / "uncertainty", 15120),
        ("rank", DIR, None),
        *extra,
    ]
    require(len(set(f for _, f, _ in sources)) == len(sources), "缺少家族")
    rows = []
    for year in mu.YEARS:
        for span in mu.SPANS:
            guide = None
            frames = []
            upper = lower = None
            expected = 0
            for name, folder, count in sources:
                root = folder / str(year)
                meta = json.loads((root / "audit.json").read_bytes())
                require(
                    meta["full"]
                    and meta["rounds"] == ROUNDS
                    and meta["seed"] == mu.SEED
                    and (count is None or meta["scheduled"] == count),
                    "口径冲突",
                )
                expected += meta["scheduled"]
                with np.load(nested.read(root, f"samples_{span}.npz")) as z:
                    if guide is None:
                        guide = z["raw"][0]
                    require(
                        np.allclose(guide, z["raw"][0], equal_nan=True), "配对样本变化"
                    )
                    upper = z["upper"] if upper is None else np.fmax(upper, z["upper"])
                    lower = z["lower"] if lower is None else np.fmax(lower, z["lower"])
                a = pd.read_csv(nested.read(root, "multiple.csv"))
                frames.append(a[a.months == span].assign(family=name, begin=year))
            valid = np.isfinite(upper) & np.isfinite(lower)
            df = pd.concat(frames, ignore_index=True).assign(total=expected)
            df["joint_lower"] = df.gap - np.quantile(upper[valid], 0.95)
            df["joint_upper"] = df.gap + np.quantile(lower[valid], 0.95)
            df["joint_tail"] = [
                (1 + (upper[valid] >= g).sum()) / (1 + valid.sum()) for g in df.gap
            ]
            rows.append(df)
    out = dest / "all_searches.csv"
    table(out, pd.concat(rows, ignore_index=True))
    dump(
        dest / "joint.json", dict(families=[k for k, _, _ in sources], file=digest(out))
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--years", nargs="+", type=int, choices=mu.YEARS, default=list(mu.YEARS)
    )
    parser.add_argument("--joint", action="store_true")
    cli = parser.parse_args()
    init()
    if cli.joint:
        joint()
        return
    x = inputs()
    for year in cli.years:
        calendar, full, cut = original(year)
        start = max(0, x["days"].searchsorted(str(year) + "0101") - 1)
        require(np.array_equal(x["days"][start + cut :], calendar.day), "日历错位")
        expected = (
            39528 * 5 + 96016 + 87368 + 9253 * 8 + (1200 if year < 2025 else 1440)
        )
        execute(
            year,
            calendar,
            full,
            cut,
            rf.NAMES,
            runs(x, year, start),
            DIR / str(year),
            ROUNDS,
            expected,
        )


if __name__ == "__main__":
    main()
