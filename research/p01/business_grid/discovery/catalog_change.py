"""八套候选的逐个坐标变化、成组置换和独立生成。方法顺序永远在历史复算前确定。"""

from time import perf_counter
from hashlib import sha256
import json
import argparse
import numpy as np
import pandas as pd
from . import (
    bank,
    catalog_source as cs,
    catalog_speed as fast,
    exits,
    market_grid as mg,
    nested,
    recipes,
    relearn as rl,
)
from .common import table, init, digest, dump
from ..settings import require

DIR = rl.DIR / "replacements"
SEED = 202612160447
SAMPLES = 64
AXES = ("window", "level", "quality", "theme", "ranking", "market", "cap", "sell")
SIZES = (3, 3, 4, 8, 8, 37, 5, 419)


def template():
    market = pd.read_csv(nested.read(cs.DIR / "recent", "markets.csv")).market.to_list()
    rows = []
    for window, level, quality, gate, rank, hot, cap, sell in bank.RULES:
        rows.append(
            (
                recipes.WINDOWS.index(window),
                level,
                quality,
                gate,
                rank,
                market.index(hot),
                recipes.GAPS.index(cap),
                sell,
            )
        )
    return np.array(rows, np.int32)


def fill(book, values):
    require(
        values.shape == (8, len(AXES))
        and (values >= 0).all()
        and (values < np.asarray(SIZES)).all(),
        "模板取值超界",
    )
    q = book.copy()
    w, level, u, g, r, m, c, s = values[q.template].T
    a = pd.Index(recipes.TYPES).get_indexer(book.setup).astype(np.int32)
    require((a >= 0).all(), "有不存在的买点")
    q["entry"] = (((((a * 3 + w) * 3 + level) * 4 + u) * 8 + g) * 8 + r).astype(
        np.int64
    )
    q["market"] = m.astype(np.int64)
    q["cap"] = c.astype(np.int64)
    q["sell"] = s.astype(np.int64)
    return q


def value_options(seller):
    grid = exits.grid()
    equal = grid[exits.AXES].eq(grid.iloc[seller][exits.AXES], axis="columns")
    nearby = grid.family.eq(grid.family.iloc[seller]) & equal.sum(axis=1).eq(
        len(exits.AXES) - 1
    )
    compare = list(
        dict.fromkeys(
            [*np.flatnonzero(nearby), *template()[:, -1], 0, 44, 128, 239, 396]
        )
    )
    return [int(i) for i in compare if i != seller]


def local(base):
    change = []
    for i in (6, 3, 0, 1, 2, 4, 5, 7):
        for j, key in enumerate(AXES):
            use = range(SIZES[j]) if key != "sell" else value_options(int(base[i, j]))
            for k in use:
                if k == base[i, j]:
                    continue
                x = base.copy()
                x[i, j] = k
                change.append(("single", i, key, int(k), x))
    return change


def group(base, rng):
    grid = exits.grid()
    branches = [
        np.array(ix) for ix in grid.groupby("family", sort=True).groups.values()
    ]
    near = [value_options(int(x)) for x in base[:, -1]]

    def independent():
        x = np.column_stack([rng.integers(k, size=len(base)) for k in SIZES]).astype(
            np.int32
        )
        for j in range(len(base)):
            x[j, -1] = rng.choice(branches[rng.integers(len(branches))])
        return x

    for i in range(SAMPLES):
        adj = base.copy()
        for j in range(len(base)):
            k = int(rng.integers(len(AXES)))
            v = int(base[j, k])
            if k == 7:
                adj[j, k] = rng.choice(near[j])
            elif k in (0, 1, 6):
                adj[j, k] = rng.choice([z for z in (v - 1, v + 1) if 0 <= z < SIZES[k]])
            else:
                adj[j, k] = int((v + rng.integers(1, SIZES[k])) % SIZES[k])
        yield "nearby", -1, "set", i, adj
        half = base.copy()
        ids = rng.choice(8, 4, replace=False)
        half[ids] = independent()[ids]
        yield "half", -1, "set", i, half
        shuffled = np.column_stack(
            [rng.permutation(base[:, j]) for j in range(len(AXES))]
        )
        yield "permute", -1, "set", i, shuffled
        reorder = base.copy()
        order = rng.permutation(len(base))
        if np.array_equal(order, np.arange(len(base))):
            order = np.roll(order, 1)
        reorder[:, -1] = base[order, -1]
        yield "sell", -1, "set", i, reorder
        yield "independent", -1, "set", i, independent()


def define():
    rng = np.random.default_rng(SEED)
    base = template()
    sets = [("base", -1, "control", 0, base), *local(base), *group(base, rng)]
    allrows = []
    seen = {}
    for task, t, step, item, x in sets:
        key = sha256(x.astype("<i4").tobytes()).hexdigest()[:24]
        seen[key] = x
        allrows.append(dict(task=task, template=t, axis=step, item=item, key=key))
    labels = pd.DataFrame(allrows)
    table(DIR / "definition.csv", labels)
    x = np.stack(list(seen.values()))
    np.savez_compressed(DIR / "presets.npz", entries=x, keys=np.array(list(seen)))
    dump(
        DIR / "presets.json",
        dict(
            code=digest(__file__),
            seed=SEED,
            tests=len(labels),
            unique=len(seen),
            sizes=SIZES,
            samples=SAMPLES,
            files={i: digest(DIR / i) for i in ("definition.csv", "presets.npz")},
        ),
    )
    print(len(labels), len(seen), labels.task.value_counts().to_dict(), flush=True)
    for stage in ("past", "recent"):
        book = pd.read_csv(
            rl.guarded.DIR
            / "switch"
            / ("early_menu" if stage == "past" else "technical")
            / "experts.csv"
        )
        require(fill(book, base).equals(book), "原参数坐标重建不符")
        for sample in x[::15]:
            alt = fill(book, sample)
            z = recipes.coordinates().iloc[alt.entry]
            require(
                np.array_equal(z.setup, alt.setup) and len(z) == 576, "替代参数映射错位"
            )


def source():
    manifest = json.loads((DIR / "presets.json").read_bytes())
    require(
        manifest["code"] == digest(__file__)
        and all(digest(DIR / key) == v for key, v in manifest["files"].items()),
        "候选配置变动",
    )
    q = pd.read_csv(DIR / "definition.csv")
    with np.load(DIR / "presets.npz") as z:
        cases = dict(zip(z["keys"], z["entries"], strict=True))
    require(
        set(cases) == set(q.key)
        and len(q) == manifest["tests"]
        and len(cases) == manifest["unique"],
        "配置缺失",
    )
    return q, cases


def import_data(early):
    dataset = rl.raw(early)
    tape = cs.load(cs.DIR / ("past" if early else "recent"))
    require(
        np.array_equal(dataset.days, tape.days)
        and np.array_equal(dataset.codes, tape.codes),
        "底稿日历变化",
    )
    cs.compare(cs.plans(tape, dataset.book), early)
    with np.load(
        nested.read(rl.DIR / "control", "past.npz" if early else "recent.npz")
    ) as z:
        reference = (z["routes"], z["high"])
    return dataset, tape, reference


def build(data, key):
    prices, tape, _ = data
    book = fill(prices.book, key)
    return prices.replacing(cs.plans(tape, book), book)


def calculate(part, total, first):
    tic = perf_counter()
    q, test = source()
    a, b = import_data(True), import_data(False)
    for i, (key, item) in enumerate(test.items()):
        if first and i >= first:
            break
        if i % total != part:
            continue
        target = DIR / key
        stamp = target / "done.json"
        if stamp.exists():
            memo = json.loads(stamp.read_bytes())
            require(
                memo["code"] == digest(__file__)
                and all(digest(target / k) == v for k, v in memo["files"].items()),
                "试验记录变化",
            )
            continue
        x, y = build(a, item), build(b, item)
        fixed = pd.concat(
            [mg.stable(x, a[2], True), mg.stable(y, b[2], False)], ignore_index=True
        )
        with fast.faster():
            adaptive, _ = rl.replay(x, y, target / "paths", original=i == 0)
        report = pd.concat(
            [adaptive.assign(ranked=True), fixed.assign(ranked=False)],
            ignore_index=True,
        )
        table(target / "outcome.csv", report)
        dump(
            stamp,
            dict(
                key=key,
                code=digest(__file__),
                files={
                    k: digest(target / k) for k in ("outcome.csv", "paths/audit.json")
                },
            ),
        )
        row = report[(report.algo == "b_r1104") & (report.begin == 2022)]
        z = q[q.key == key].iloc[0]
        print(
            i + 1,
            len(test),
            z.task,
            z.template,
            z.axis,
            z["item"],
            row.equity.round(3).tolist(),
            round(perf_counter() - tic, 1),
            flush=True,
        )
    if total == 1 and not first:
        summarize()


def summarize():
    labels, entries = source()
    results = []
    for key in entries:
        path = DIR / key
        record = json.loads((path / "done.json").read_bytes())
        require(
            record["code"] == digest(__file__)
            and all(digest(path / k) == v for k, v in record["files"].items()),
            "结果不一致",
        )
        results.append(pd.read_csv(path / "outcome.csv").assign(key=key))
    all_points = labels.merge(
        pd.concat(results, ignore_index=True), on="key", validate="many_to_many"
    )
    require(len(all_points) == len(labels) * 18 * len(rl.PROFILES), "漏算试验组合")
    table(DIR / "scores.parquet", all_points)
    dump(
        DIR / "audit.json",
        dict(
            total=len(all_points),
            unique=len(entries),
            trials=len(labels),
            files={
                k: digest(DIR / k)
                for k in ("scores.parquet", "definition.csv", "presets.npz")
            },
        ),
    )
    print(len(all_points), len(entries), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("action", choices=["define", "calculate", "summary"])
    cli.add_argument("--part", type=int, default=0)
    cli.add_argument("--total", type=int, default=1)
    cli.add_argument("--first", type=int)
    a = cli.parse_args()
    init()
    require(0 <= a.part < a.total, "配置分段越界")
    if a.action == "define":
        define()
    elif a.action == "summary":
        summarize()
    else:
        calculate(a.part, a.total, a.first)


if __name__ == "__main__":
    main()
