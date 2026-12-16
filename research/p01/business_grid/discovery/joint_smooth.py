"""同月的邻近行情与价格条件先汇总再选前两名，同日选股只用收盘结果。"""

import argparse
from itertools import product
import json
from time import perf_counter
from types import SimpleNamespace

import numpy as np
import pandas as pd
from numba import njit, prange

from . import joint_state as js, joint_grade as jg, nested, relearn as rl
from .common import init, digest, dump, table
from ..settings import require

DIR = jg.ji.DIR / "smoothing"
CENTER = jg.WIDTHS.index(10)
WIDTH = (0, 1, 2, 3, 5, 10)
MARKET = (0, 1, 2, 5)
OPERATORS = ("median", "mean")
GATE = ("individual", "majority")
NAMES = ("majority", "plurality", "confirm")
PRIMARY = (2, 1, "median", "individual")


def windows(r):
    return np.flatnonzero(abs(np.array(jg.WIDTHS) - 10) <= r)


def neighbors(z, r):
    mask = (
        z.conditions.study.eq("grid")
        & z.conditions.hot.sub(50).abs().le(r)
        & z.conditions.limit.sub(80).abs().le(r)
    )
    keys = z.conditions.key[mask].tolist()
    items = {k: js.read(z, k) for k in set(keys)}
    return np.stack([items[k][0] for k in keys]), np.stack([items[k][1] for k in keys])


@njit(cache=True, parallel=True)
def aggregate(matrix, used):
    n = len(matrix) * len(used)
    out = np.full((2, matrix.shape[2]), -1e8)
    for j in prange(matrix.shape[2]):
        values = np.empty(n, np.float64)
        m = 0
        total = 0.0
        for k in range(len(matrix)):
            for i in used:
                v = matrix[k, i, j]
                if v > -1e7:
                    total += v
                    values[m] = v
                    m += 1
        if 2 * m > n:
            out[0, j] = np.median(values[:m])
            out[1, j] = total / m
    return out


def robust(grades, gates, r):
    use = windows(r)
    dims = grades.shape
    values = aggregate(grades.reshape(dims[0], dims[1], -1), use)
    support = gates[:, use].sum(axis=(0, 1), dtype=np.int32)
    accepted = 2 * support > len(use) * len(gates)
    return values.reshape(2, *dims[2:]), accepted


@njit(cache=True, parallel=True)
def vote(stocks, used, center, code_order):
    # 不接受卖出日、次日开盘或成交状态作为参数。
    out = np.full((3, stocks.shape[1], stocks.shape[2]), -1, np.int16)
    for i in prange(stocks.shape[1]):
        for t in range(stocks.shape[2]):
            count = 0
            best = -1
            central = stocks[center, i, t]
            agrees = 0
            for a in used:
                j = stocks[a, i, t]
                if j < 0:
                    continue
                agrees += int(j == central)
                v = 0
                for b in used:
                    v += int(stocks[b, i, t] == j)
                if v > count or (v == count and code_order[j] < code_order[best]):
                    best = j
                    count = v
            if best < 0:
                continue
            if 2 * count > len(used):
                out[0, i, t] = best
            if 3 * count >= len(used):
                out[1, i, t] = best
            if central >= 0 and 2 * agrees > len(used):
                out[2, i, t] = central
    return out


def sales(stocks, sold, choices, used):
    out = np.full_like(choices, -1)
    known = np.zeros_like(choices, dtype=bool)
    for i in used:
        hit = (choices >= 0) & (choices == stocks[i])
        same = hit & known
        require(
            not (same & (out != sold[i])).any(), "同一信号日同标的卖点或成交状态不同"
        )
        np.copyto(out, np.broadcast_to(sold[i], out.shape), where=hit)
        known |= hit
    require(np.array_equal(known, choices >= 0), "投票产生了历史上不存在的候选")
    return out


def portfolio(section):
    x = section.data
    positions = [x.picks[:, 1]]
    exits = [x.sold[:, 1]]
    labels = []
    for r in WIDTH:
        use = windows(r)
        choices = vote(x.picks[:, 1], use, CENTER, np.argsort(np.argsort(x.codes)))
        leave = sales(x.picks[:, 1], x.sold[:, 1], choices, use)
        if r == 0:
            require(
                (choices == x.picks[CENTER, 1]).all()
                and (leave == x.sold[CENTER, 1]).all(),
                "单窗口投票未复现",
            )
        else:
            positions.append(choices)
            exits.append(leave)
            labels.extend((r, label) for label in NAMES)

    # simulation 接口只取第二个风险口径，按广播视图复用该口径。
    def reshape(pieces):
        arr = np.concatenate(pieces, axis=0)
        return np.broadcast_to(arr[:, None], (len(arr), 3, *arr.shape[1:]))

    return SimpleNamespace(
        **{
            **vars(section),
            "data": SimpleNamespace(picks=reshape(positions), sold=reshape(exits)),
        }
    ), labels


def prepare():
    z = js.data()
    _, z.base, z.mask = js.read(z, next(iter(z.keys)))
    z.original = (z.past, z.recent)
    z.past, a = portfolio(z.past)
    z.recent, b = portfolio(z.recent)
    require(a == b, "共识方案不一致")
    single = len(jg.WIDTHS) + np.arange(len(a))
    sep = pd.DataFrame(np.asarray(jg.WIDTHS)[js.BATCH], columns=["w3", "w6"]).assign(
        radius=0, rule="actual"
    )
    votes = pd.DataFrame(a, columns=["radius", "rule"]).assign(w3=10, w6=10)
    z.pairs = pd.concat([sep, votes], ignore_index=True)
    z.widths = np.vstack([js.BATCH, np.column_stack([single, single])])
    return z


def calculate(z, grades, support, policy):
    active = (
        z.base if policy == "individual" else np.broadcast_to(support, z.base.shape)
    )
    extra = len(z.pairs) - len(js.BATCH)
    gate = np.concatenate(
        [active, np.broadcast_to(active[CENTER], (extra, *active.shape[1:]))]
    )
    chosen = js.route(z, grades[None], np.zeros((1, 2), np.int32))
    orders = np.tile(chosen, (len(z.pairs), 1, 1, 1))
    split = len(z.past.days)
    items = []
    for section, sl in ((z.past, slice(0, split)), (z.recent, slice(split, None))):
        items.append(
            js.simulation(
                section, z, orders, z.widths, z.mask[sl], gate[:, :, sl], z.climates
            )
        )
    return np.concatenate(items, axis=-2), chosen[0]


def checklist():
    yield PRIMARY
    for m, w, k, g in product(MARKET, WIDTH, OPERATORS, GATE):
        if (w, m, k, g) != PRIMARY:
            yield w, m, k, g


def run(limit):
    tic = perf_counter()
    z = prepare()
    experiment = (
        pd.DataFrame(
            list(checklist()), columns=["window", "market", "operator", "gate"]
        )
        .rename_axis("id")
        .reset_index()
    )
    table(DIR / "policies.csv", experiment)
    table(DIR / "execution.csv", z.pairs)
    records = []
    cache = epoch = None
    for row in experiment.itertuples():
        if limit and row.id >= limit:
            return
        folder = DIR / str(row.id)
        if (folder / "audit.json").is_file():
            audit = json.loads((folder / "audit.json").read_bytes())
            require(audit["code"] == digest(__file__), "汇总版本有变")
            f = nested.read(folder, "scores.npz")
            with np.load(f) as saved:
                scores = saved["scores"]
        else:
            if epoch != row.market:
                cache = None
                cache = neighbors(z, row.market)
                epoch = row.market
                prev = None
            if prev != row.window:
                values, support = robust(*cache, row.window)
                prev = row.window
            grade = values[OPERATORS.index(row.operator)]
            scores, chosen = calculate(z, grade, support, row.gate)
            if row.window == row.market == 0:
                i = np.flatnonzero((js.BATCH == CENTER).all(axis=1))[0]
                js.compare(scores[i], z.labels, js.cg.DIR / "width/10_10")
            folder.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(
                folder / "scores.npz",
                scores=scores,
                labels=z.labels,
                methods=js.VALUES,
                years=js.SPLITS,
                orders=chosen,
                gate=support,
            )
            dump(
                folder / "audit.json",
                dict(
                    code=digest(__file__),
                    kernel=digest(js.jk.__file__),
                    files={"scores.npz": digest(folder / "scores.npz")},
                ),
            )
        center = (z.pairs.w3 == 10) & (z.pairs.w6 == 10) & z.pairs.rule.eq("actual")
        a = scores[int(np.flatnonzero(center)[0])]
        index = pd.MultiIndex.from_product(
            [z.labels, js.VALUES, js.SPLITS], names=["state", "algo", "begin"]
        )
        frame = pd.DataFrame(
            a.reshape(-1, 4), columns=rl.bank.DAILY, index=index
        ).reset_index()
        frame["win"] = frame.w / frame.n.replace(0, np.nan)
        result = rl.bank.utility.annotate(frame).assign(id=row.id)
        records.append(result)
        focus = result[result.begin.eq(2022) & result.algo.eq("b_r1104")].set_index(
            "state"
        )
        print(
            row.id,
            row.window,
            row.market,
            row.operator,
            row.gate,
            focus.loc[["PC4994", "control", "compact", "PC40827"], "equity"]
            .round(3)
            .tolist(),
            round(perf_counter() - tic, 2),
            flush=True,
        )
    actual = experiment.merge(pd.concat(records, ignore_index=True), on="id")
    table(DIR / "center.parquet", actual)
    dump(
        DIR / "audit.json",
        dict(
            policies=len(experiment),
            executions=len(z.pairs),
            rows=len(actual) * len(z.pairs),
            files={
                f: digest(DIR / f)
                for f in ("center.parquet", "policies.csv", "execution.csv")
            },
            source=digest(__file__),
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--limit", type=int)
    opts = cli.parse_args()
    init()
    run(opts.limit)


if __name__ == "__main__":
    main()
