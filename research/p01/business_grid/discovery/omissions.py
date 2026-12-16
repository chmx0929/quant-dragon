"""跳过历史拟单的反事实压力测试，保留原定预案及真实股数状态独立重算。"""

import argparse
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    bank,
    basket,
    continuity as ct,
    continuity_review as cr,
    continuity_variants as cv,
    guarded,
    period_bank as pb,
    rank_slots as slots,
    rolling,
    utility,
)
from .common import init, digest, dump, table
from ..settings import require

DIR = ct.DIR / "omissions"
SEED = 2026121603
SIZES = (1, 3, 5)


@njit(cache=True)
def void(order, picks, ix):
    candidate = order.copy()
    for s in range(len(ix)):
        t, j = ix[s]
        if t < 0:
            continue
        for k in range(len(order)):
            r = order[k, t]
            if r >= 0 and picks[r, t] == j:
                candidate[k, t] = -1
    return candidate


@njit(cache=True, parallel=True)
def many(order, enabled, picks, sold, opening, mark, start, stop, weight, miss):
    scores = np.empty((len(miss), 4))
    for i in prange(len(miss)):
        route = void(order, picks, miss[i])
        positions, n, w = ct.two(
            route, enabled, picks, sold, opening, mark, start, stop, weight == 1.0
        )
        first = weight * positions[0] + (1.0 - weight) * positions[1]
        scores[i, 0], scores[i, 1], scores[i, 2], scores[i, 3] = rolling.stats(
            first, n, w, 0, stop - start
        )
    return scores


def targets(b):
    online = rolling.control(b.a)
    original = np.full((2, b.size[1]), -1, np.int16)
    original[0] = 0
    common = guarded.DIR / "fixed"
    yield (
        "online",
        online,
        original,
        np.ones(online.size, bool),
        1.0,
        pd.read_parquet(common / "orders.parquet"),
        utility.annotate(pd.read_csv(common / "controls.csv")),
    )
    orders = cr.read(cr.DIR, "orders.parquet")
    ref = cr.read(cr.DIR, "comparison.csv")
    settings = ct.layout()[3]
    with np.load(ct.DIR / "recent/schedule.npz") as src:
        order, enabled = src["order"], src["enabled"]
    for key, label in zip(cv.KEYS, cv.NAMES, strict=True):
        cfg = settings.loc[key]
        yield (
            label,
            b,
            order[cfg.group],
            enabled[cfg.gate],
            cfg["first"],
            orders[orders.algo == label],
            ref[ref.algo == label],
        )


def score(b, order, enabled, first, weight, requests):
    raw = many(
        order,
        enabled,
        b.picks,
        b.sold,
        b.opening,
        b.mark,
        first,
        b.size[1],
        weight,
        requests,
    )
    z = pd.DataFrame(raw, columns=bank.DAILY)
    z[["n", "w"]] = z[["n", "w"]].astype(int)
    z["win"] = z.w / z.n.replace(0, np.nan)
    return utility.annotate(z)


def replay(b, order, enabled, start, weight, values, requests, summary):
    single = weight == 1.0
    topic = np.full(b.size, -1, np.int16) if single else basket.contexts(b)
    design = slots.designs().iloc[24 if single else 0].copy()
    design["width"] = int(design.seats)
    for ix in values:
        alt = void(order, b.picks, requests[ix])
        adj = alt[: design.width]
        h, o = slots.verify(b, adj, enabled, topic, design, start, b.size[1])
        if len(o):
            missing = {(int(t), int(j)) for t, j in requests[ix]}
            require(
                all((v.t - b.a.begin, v.j) not in missing for v in o.itertuples()),
                "强制缺席未生效",
            )
        nav = h.nav if single else weight * h.slot_0 + (1.0 - weight) * h.slot_1
        v = rolling.stats(nav.to_numpy(), h.n.to_numpy(), h.w.to_numpy(), 0, len(h))
        require(
            np.allclose(
                v, summary.loc[ix, bank.DAILY].to_numpy(float), rtol=1e-10, atol=1e-10
            ),
            "独立账户的缺席测试有差异",
        )


def experiments(b, order, closed):
    records = []
    trials = []

    def push(category, case, pairs):
        records.append(dict(method=category, group=str(case), proposals=len(pairs)))
        trials.append(np.asarray(pairs, np.int32).reshape(-1, 2))

    push("原序", "全部", [])
    for r in closed.itertuples():
        push("缺单", f"{r.signal}/{r.code}", [(r.t - b.a.begin, r.j)])
    for kind, ascending in (("最高收益", False), ("最低收益", True)):
        ranked = closed.sort_values(
            ["net", "signal", "code"], ascending=[ascending, True, True]
        )
        for size in SIZES:
            chosen = ranked.head(size)
            push(kind, size, list(zip(chosen.t - b.a.begin, chosen.j)))
    slot, t = np.nonzero(order >= 0)
    stock = b.picks[order[slot, t], t]
    ix = stock >= 0
    stock = stock[ix]
    t = t[ix]
    themes = b.tags.theme[t + b.a.begin, stock]
    for j in closed.j.unique():
        take = stock == j
        push("缺股票", b.a.p.codes[j], list(zip(t[take], stock[take])))
    for k in closed.k.unique():
        if k < 0:
            continue
        take = themes == k
        push("缺概念", b.tags.names[k], list(zip(t[take], stock[take])))
    mx = max(map(len, trials))
    skip = np.full((len(records), mx, 2), -1, np.int32)
    for j, pair in enumerate(trials):
        skip[j, : len(pair)] = pair
    return pd.DataFrame(records), skip


def schedule(closed, first, rounds, rng):
    pairs = closed[["t", "j"]].to_numpy(np.int32)
    pairs[:, 0] -= first
    require(len(pairs) >= max(SIZES), "交易不足")
    indices = np.argsort(rng.random((rounds, len(pairs))), axis=1)[:, : max(SIZES)]
    return pairs[indices]


def compare(z, control, benchmark):
    result = dict(
        sims=len(z),
        ahead=float((z.combined > benchmark.combined).mean()),
        stressed=float((z.combined.to_numpy() > control.combined.to_numpy()).mean()),
    )
    for k in ("combined", "win", "dd", "equity"):
        for n in (5, 50, 95):
            result[k + str(n)] = float(np.nanpercentile(z[k], n))
    return result


def analyze(b, rounds):
    tick = perf_counter()
    rng = np.random.default_rng(SEED)
    paths = []
    stress = []
    files = []
    controls = {}
    original = {}
    checked = 0
    for name, current, order, flags, weight, orders, ref in targets(b):
        for y in range(2022, 2027):
            first = max(0, b.stamp(str(y) + "0101") - 1)
            closed = orders[(orders.begin == y) & orders.exit.ne("")].reset_index(
                drop=True
            )
            expected = ref[ref.begin == y].iloc[0]
            outcomes, requests = experiments(current, order, closed)
            z = score(current, order, flags, first, weight, requests)
            require(
                np.allclose(
                    z.loc[0, bank.DAILY],
                    expected[bank.DAILY].to_numpy(float),
                    rtol=1e-11,
                    atol=1e-11,
                ),
                "原账户未对齐",
            )
            ids = np.unique(
                [
                    0,
                    len(closed),
                    len(closed) + 2,
                    z.combined.idxmin(),
                    z.combined.idxmax(),
                    len(z) - 1,
                ]
            )
            replay(current, order, flags, first, weight, ids, requests, z)
            checked += len(ids)
            frame = pd.concat([outcomes, z], axis=1).assign(algo=name, begin=y)
            frame["gap"] = frame.combined - frame.combined.iat[0]
            paths.append(frame)
            trial = schedule(closed, current.a.begin, rounds, rng)
            for k in SIZES:
                sample = np.ascontiguousarray(trial[:, :k])
                z = score(current, order, flags, first, weight, sample)
                if name == "online":
                    controls[y, k] = z
                    original[y] = expected
                rec = compare(z, controls[y, k], original[y])
                stress.append(dict(algo=name, begin=y, missing=k, **rec))
                files.append(
                    z.assign(algo=name, begin=y, missing=k, draw=np.arange(rounds))
                )
                replay(current, order, flags, first, weight, [0], sample, z)
                checked += 1
        print(name, checked, round(perf_counter() - tick, 1), flush=True)
    output = DIR if rounds == 10000 else DIR / str(rounds)
    for k, x in (
        ("cases.csv", pd.concat(paths, ignore_index=True)),
        ("random.csv", pd.DataFrame(stress)),
        ("samples.parquet", pd.concat(files, ignore_index=True)),
    ):
        table(output / k, x)
    dump(
        output / "audit.json",
        dict(
            seed=SEED,
            trials=rounds,
            checks=checked,
            files={
                f.name: digest(f)
                for f in output.iterdir()
                if f.suffix in (".csv", ".parquet")
            },
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--rounds", type=int, default=10000)
    opt = cli.parse_args()
    init()
    with pb.assets(False) as b:
        analyze(b, opt.rounds)


if __name__ == "__main__":
    main()
