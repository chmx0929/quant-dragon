"""在选参期内独立对照普通得分和相邻参数结果，然后封存对应索引。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd
from . import line_distribution as ld, line_neighbors as ln, nested
from .common import init, table, dump, digest
from ..settings import require

DIR = ld.DIR / "training"
PERIODS = (("past", 4), ("pre2020", 2), ("formation", 3))
LINES = (5, 673, 678)
SEED = 202612160630


def candidates(stage):
    x, y, sales, _ = ld.tables(stage)
    a = ln.windows(x)
    b = ln.markets(y)
    family, names, c = ln.kernel.nearest(sales)
    return a, b, c, family, names


def performance(stage):
    items = PERIODS[:2] if stage == "past" else PERIODS[2:]
    mapping = ld.tables(stage)[-1]
    memory = np.empty((int(mapping.max()) + 1, 419), np.float64)
    for i, (tag, years) in enumerate(items):
        used = 0
        for a, b, raw in ld.lc.stream(ld.source(tag)):
            require(a == used, "数据分块丢失")
            ln.normalized(raw, years, memory[a:b], i)
            used = b
        require(used == len(memory) and np.isfinite(memory).all(), "训练数据长度不符")
        print(tag, used, float(memory[0, 0]), flush=True)
    return memory


def recalc(frame, payload, adjacency, late):
    mem, prev, other, new = payload
    records = []

    def lookup(key):
        a = mem[prev[key[:3]], key[3]]
        if not late:
            return a
        b = other[new[key[:3]], key[3]]
        if min(a, b) <= ln.VALID:
            return ln.INVALID
        return 0.5 * (a + b)

    for row in frame.itertuples():
        key = (row.line, row.market, row.cap, row.sell)
        x = lookup(key)
        tests = list(ln.neighbors(key, *adjacency))
        values = np.array([max(-10.0, lookup(t)) for t in tests])
        require(len(tests) == len(set(tests)) and key not in tests, "有重复邻近项")
        robust = 0.5 * (x + values.mean() - values.std())
        expected = x if row.style == "raw" else robust
        require(abs(expected - row.metric) < 1.0e-7, "邻域复算不同")
        records.append(
            dict(
                line=row.line,
                market=row.market,
                cap=row.cap,
                sell=row.sell,
                count=len(tests),
                core=x,
                avg=values.mean(),
                sd=values.std(),
                robust=robust,
            )
        )
    return pd.DataFrame(records)


def train(late, mem, prev, other, new, limit=0):
    tic = perf_counter()
    windows, markets, sales, family, names = candidates("past")
    payload = (mem, prev, other, new)
    budget = limit or len(prev)
    blocks = []
    grades = []
    for lo in range(0, budget, 12):
        hi = min(lo + 12, budget)
        ix, score = ln.pick(
            *payload, windows, markets, sales, family, len(names), late, lo, hi
        )
        blocks.append(ix)
        grades.append(score)
        if lo % 120 == 0 or hi == budget:
            print(late, hi, budget, round(perf_counter() - tic, 1), flush=True)
    ix = np.vstack(blocks)
    grades = np.vstack(grades)
    row, group, style, scope = np.where(ix >= 0)
    market, cap, sell = np.unravel_index(
        ix[row, group, style, scope], (prev.shape[1], 5, 419)
    )
    frame = pd.DataFrame(
        dict(
            line=row,
            market=market,
            cap=cap,
            sell=sell,
            subset=names[group],
            style=np.where(style == 0, "raw", "stable"),
            scope=np.where(scope == 0, "all", "core"),
            metric=grades[row, group, style, scope],
        )
    )
    frame = ld.annotate(frame)
    require(
        (frame.family == frame.subset).all()
        and (frame.loc[frame.scope == "core", "market"] < 28).all(),
        "家族错位",
    )
    by = ["style", "scope"]
    frame = frame.sort_values(
        [*by, "metric", *ld.SELECT],
        ascending=[True, True, False, True, True, True, True],
    )
    for col, extra in [("rank", []), ("within", ["subset"]), ("entry", ["line"])]:
        frame[col] = frame.groupby([*by, *extra]).cumcount() + 1
    check = frame[
        (frame["rank"] <= 5)
        | (frame.within == 1)
        | ((frame.entry == 1) & frame.line.isin(LINES))
    ]
    inspect = pd.concat(
        [check, frame.sample(min(1600, len(frame)), random_state=SEED % 2**32)],
        ignore_index=True,
    )
    audit = recalc(inspect, payload, (windows, markets, sales), late)
    year = 2024 if late else 2021
    dest = DIR / str(year)
    if limit:
        print(year, len(frame), len(audit), flush=True)
        return
    table(dest / "ranked.parquet", frame)
    table(dest / "primary.csv", check)
    table(dest / "checks.csv", audit)
    tags = PERIODS if late else PERIODS[:2]
    np.savez_compressed(
        dest / "adjacency.npz", windows=windows, markets=markets, exits=sales
    )
    dump(
        dest / "audit.json",
        dict(
            until=year,
            nominal=prev.size * 419,
            points=len(frame),
            checked=len(audit),
            kernel=digest(ln.__file__),
            source=digest(__file__),
            inputs={tag: digest(ld.source(tag) / "audit.json") for tag, _ in tags},
            files={
                f: digest(dest / f)
                for f in (
                    "ranked.parquet",
                    "primary.csv",
                    "checks.csv",
                    "adjacency.npz",
                )
            },
        ),
    )
    print(
        year,
        check[check["rank"].eq(1)][["style", "scope", *ld.SELECT, "metric"]]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


def review():
    keys = []
    # 每条均线、每个卖点家族在训练期只选一条。后期只读取这些预选坐标。
    for year in (2021, 2024):
        rank = pd.read_parquet(nested.read(DIR / str(year), "ranked.parquet"))
        keys.append(
            rank[
                [*ld.SELECT, "scope", "style", "metric", "rank", "within", "entry"]
            ].assign(until=year)
        )
    choices = pd.concat(keys, ignore_index=True)
    table(DIR / "candidates.parquet", choices)
    rows = choices[ld.SELECT].drop_duplicates()
    for tag in ld.lc.SAMPLES:
        mx = pd.read_csv(nested.read(ld.DIR / "distribution" / tag, "max.csv"))
        rows = pd.concat([rows, mx[ld.SELECT]], ignore_index=True)
    base = pd.DataFrame([(line, 33, 0, 183) for line in LINES], columns=ld.SELECT)
    rows = (
        pd.concat([rows, base], ignore_index=True)
        .drop_duplicates()
        .reset_index(drop=True)
    )
    focus = choices[choices["rank"] <= 10][ld.SELECT].drop_duplicates()
    adj = candidates("recent")[:3]
    moves = []
    for i, key in enumerate(
        pd.concat([base, focus]).drop_duplicates().itertuples(index=False, name=None)
    ):
        for case in [key, *ln.neighbors(key, *adj)]:
            moves.append((i, *case, case == key))
    matrix = pd.DataFrame(moves, columns=["origin", *ld.SELECT, "center"])
    table(DIR / "variants.csv", matrix)
    rows = (
        pd.concat([rows, matrix[ld.SELECT]], ignore_index=True)
        .drop_duplicates()
        .reset_index(drop=True)
    )
    table(DIR / "keys.parquet", ld.annotate(rows))
    best = choices[
        (choices["rank"] == 1) | ((choices.entry == 1) & choices.line.isin(LINES))
    ]
    reports = []
    for tag in ld.lc.SAMPLES:
        estimate = ld.recover(tag, rows)
        one = pd.concat([rows, estimate], axis=1)
        table(DIR / f"{tag}.parquet", one)
        reports.append(best.merge(one, validate="many_to_one").assign(sample=tag))
        mx = pd.read_csv(nested.read(ld.DIR / "distribution" / tag, "max.csv"))
        back = mx[ld.SELECT + ["maximum", "objective"]].merge(
            one, validate="many_to_one"
        )
        target = back[list(ld.utility.CHOICES)].to_numpy()[
            np.arange(len(back)),
            pd.Index(ld.utility.CHOICES).get_indexer(back.objective),
        ]
        require(
            len(back) == len(mx) and np.allclose(target, back.maximum), "极值取回不一致"
        )
        print(tag, len(rows), len(back), flush=True)
    output = pd.concat(reports, ignore_index=True)
    table(DIR / "transfer.csv", output)
    print(
        output[
            (output["rank"] == 1)
            & (output.scope == "all")
            & (
                ((output.until == 2021) & output["sample"].eq("recent"))
                | ((output.until == 2024) & output["sample"].eq("later"))
            )
        ][["until", "style", "sample", *ld.SELECT, "win", "equity", "dd", "n"]]
        .round(4)
        .to_string(index=False),
        flush=True,
    )
    dump(
        DIR / "audit.json",
        dict(
            source=digest(__file__),
            tests=len(rows),
            files={
                p.name: digest(p)
                for p in DIR.iterdir()
                if p.suffix in (".parquet", ".csv")
            },
        ),
    )


def main():
    init()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=["both", "past", "review"])
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    if args.task == "review":
        review()
        return
    for j in range(3):
        require(
            ld.tables("past")[j].equals(ld.tables("recent")[j]), "分段参数定义出现差别"
        )
    prev = ld.tables("past")[-1]
    new = ld.tables("recent")[-1]
    mem = performance("past")
    train(False, mem, prev, mem, prev, args.limit)
    if args.task == "both":
        other = performance("recent")
        train(True, mem, prev, other, new, args.limit)


if __name__ == "__main__":
    main()
