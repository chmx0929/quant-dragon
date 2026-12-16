"""有限网格穷举。保存参数映射与分块计费结果，按不同样本段独立排序。"""

import argparse
import gc
import json
from time import perf_counter

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import audit, design, events, kernel
from .settings import OUT, check, csv, require

GRID = OUT / "grids"
MAIN_MODES = (
    "online",
    "joint",
    "joint_strict",
    "joint_bull",
    "joint_fast",
    "joint_slow",
)
CONTROL = ("online", "joint")
BOOKS = ("base", "quick", "long")
NAMES = ("full", "train", "balanced", "risk", "dominant")


def scores(flat, baseline):
    equity, dd, train, screen, n, w, early, _, m25, _ = flat.T
    win = w / np.maximum(n, 1)
    match = (n >= 80) & (dd <= baseline["dd"] + 1e-12)
    yield equity
    yield np.where(early >= 40, train, -np.inf)
    yield np.where(
        (early >= 40) & (m25 >= 10),
        np.minimum(np.log(train) / 3, np.log(screen / train)),
        -np.inf,
    )
    yield np.where(match, equity, -np.inf)
    yield np.where(
        match
        & (win >= baseline["win"] - 1e-12)
        & (equity > baseline["equity"] + 1e-10),
        equity,
        -np.inf,
    )


def best_of(data, baseline, bid, sid):
    flat = data.reshape(-1, len(kernel.FIELDS))
    rows = []
    for name, score in zip(NAMES, scores(flat, baseline), strict=True):
        take = int(np.argmax(score))
        if not np.isfinite(score[take]):
            continue
        b, s = divmod(take, len(sid))
        rows.append(
            dict(
                choice=name,
                score=score[take],
                buy_id=bid[b],
                sell_id=sid[s],
                **dict(zip(kernel.FIELDS, flat[take], strict=True)),
            )
        )
    return rows


def winners(rows):
    return (
        pd.DataFrame(rows)
        .sort_values(
            ["choice", "score", "buy_id", "sell_id"],
            ascending=[True, False, True, True],
            kind="stable",
        )
        .drop_duplicates("choice")
    )


def checksum(x, buys, sells, best, examples):
    for row in (
        pd.concat([best, pd.DataFrame(examples)])
        .drop_duplicates(["buy_id", "sell_id"])
        .itertuples()
    ):
        b, s = int(row.buy_id), int(row.sell_id)
        h, o = audit.trace(x, buys[b], sells[s])
        audit.verify_summary([getattr(row, f) for f in kernel.FIELDS], h, o)


def one(a, mode, grid, buys, sells, baseline):
    start = perf_counter()
    slug = f"{grid}_{a.book}_{mode}"
    folder = GRID / slug
    folder.mkdir(parents=True, exist_ok=True)
    print("start", slug, flush=True)
    x = events.tape(a, mode, stock=grid == "stock")
    print("signals", len(x.df), flush=True)
    comp, bid, binv, sid, sinv = kernel.compress(x, buys, sells)
    bweight, sweight = np.bincount(binv), np.bincount(sinv)
    np.savez_compressed(folder / "maps.npz", buys=bid[binv], sells=sid[sinv])
    file = folder / "results.tmp"
    totals = dict(
        count=0, better=0, draw=0, dominant=0, both=0, positive=0, training=0, robust=0
    )
    tops = []
    examples = []
    rows = 0
    size = max(1, 500000 // len(sid))
    writer = None
    benchmark = baseline["equity"]
    try:
        for i in range(0, len(bid), size):
            j = min(len(bid), i + size)
            data = kernel.batch(comp[0][i:j], *comp[1:])
            require(np.isfinite(data).all() and (data[:, :, 0] > 0).all(), "账户无效")
            rows += len(data) * len(sid)
            weights = bweight[i:j, None] * sweight
            eq, dd, tr, screen, n, w, early, _, m25, _ = np.moveaxis(data, 2, 0)
            better = eq > benchmark + 1e-10
            risk = dd <= baseline["dd"] + 1e-12
            train = early >= 40
            total = better & risk & (n >= 80) & (w >= baseline["win"] * n - 1e-9)
            stats = (
                ("better", better),
                ("draw", risk),
                ("both", better & risk),
                ("dominant", total),
                ("positive", eq > 1 + 1e-12),
                ("training", train),
                ("robust", train & (m25 >= 10)),
            )
            totals["count"] += int(weights.sum())
            for key, mask in stats:
                totals[key] += int(weights[mask].sum())
            tops.extend(best_of(data, baseline, bid[i:j], sid))
            if not examples or (i // size) % max(1, len(bid) // (size * 5)) == 0:
                h = (i + 29) % len(data)
                k = (i + 37) % len(sid)
                examples.append(
                    dict(
                        buy_id=bid[i + h],
                        sell_id=sid[k],
                        **dict(zip(kernel.FIELDS, data[h, k], strict=True)),
                    )
                )
            f = kernel.frame(data, bid[i:j], sid)
            tab = pa.Table.from_pandas(f, preserve_index=False)
            if writer is None:
                writer = pq.ParquetWriter(
                    file, tab.schema, compression="zstd", compression_level=2
                )
            writer.write_table(tab)
            if i // size % 60 == 0:
                print(
                    "done",
                    j,
                    "/",
                    len(bid),
                    round(perf_counter() - start, 1),
                    flush=True,
                )
    finally:
        if writer:
            writer.close()
    require(
        totals["count"] == len(buys) * len(sells)
        and pq.ParquetFile(file).metadata.num_rows == rows,
        "漏算",
    )
    best = winners(tops)
    checksum(x, buys, sells, best, examples)
    best["slug"] = slug
    best.to_csv(folder / "winners.csv", index=False)
    file.replace(folder / "results.parquet")
    info = dict(
        grid=grid,
        book=a.book,
        mode=mode,
        slug=slug,
        signals=len(x.df),
        buy_coords=len(buys),
        sell_coords=len(sells),
        b_paths=len(bid),
        s_paths=len(sid),
        evaluated=rows,
        audit_rows=len(examples) + len(best),
        seconds=round(perf_counter() - start, 2),
        **totals,
    )
    (folder / "done.json").write_text(json.dumps(info, indent=2), encoding="utf8")
    print(info, flush=True)
    print(
        best[
            ["choice", "buy_id", "sell_id", "equity", "dd", "train", "screen", "n", "w"]
        ].to_string(index=False),
        flush=True,
    )


def collect():
    items = [json.loads(f.read_bytes()) for f in sorted(GRID.glob("*/done.json"))]
    items = [i for i in items if i["mode"] in MAIN_MODES]
    totals = pd.DataFrame(items)
    best = pd.concat([pd.read_csv(GRID / i["slug"] / "winners.csv") for i in items])
    csv("grid_totals.csv", totals)
    csv("grid_best.csv", best)
    return totals, best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--books", nargs="+", choices=BOOKS, default=BOOKS)
    ap.add_argument("--modes", nargs="+", choices=MAIN_MODES, default=MAIN_MODES)
    ap.add_argument(
        "--grids",
        nargs="+",
        choices=("strategy", "stock"),
        default=("strategy", "stock"),
    )
    ap.add_argument("--resume", action="store_true")
    opt = ap.parse_args()
    check()
    a = events.assets()
    baseline = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"].to_dict()
    print("baseline", baseline["equity"], baseline["dd"], flush=True)
    for book in opt.books:
        events.with_book(a, book)
        for grid in opt.grids:
            buys, sells = design.grid(grid)
            for mode in opt.modes:
                if grid == "stock" and mode not in CONTROL:
                    continue
                if (
                    opt.resume
                    and (GRID / f"{grid}_{book}_{mode}" / "done.json").exists()
                ):
                    continue
                one(a, mode, grid, buys, sells, baseline)
                collect()
                gc.collect()


if __name__ == "__main__":
    main()
