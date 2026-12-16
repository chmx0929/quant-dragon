"""独立读回每个结果文件。对原始坐标而非代表行抽查，验证等价映射和所有分块计数。"""

import argparse
from hashlib import sha256
import json

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from . import (
    audit,
    by_strategy as ds,
    design,
    events,
    extensions,
    inside,
    kernel,
    role_axes,
)
from . import search, summarize
from .attribution import CORE
from .settings import check, csv, require, save


def digest(path):
    with path.open("rb") as f:
        h = sha256()
        while data := f.read(4 * 1024 * 1024):
            h.update(data)
    return h.hexdigest()


def validate_map(folder, b, s, meta):
    with np.load(folder / "maps.npz") as d:
        rep = d["buys"].astype(int)
        exit_id = d["sells"].astype(int)
    for a, n, m in ((rep, len(b), meta["b_paths"]), (exit_id, len(s), meta["s_paths"])):
        require(
            len(a) == n
            and (a >= 0).all()
            and (a <= np.arange(n)).all()
            and len(np.unique(a)) == m
            and np.array_equal(a[a], a),
            "代表行映射无效",
        )
    require(
        len(b) * len(s) == meta["count"]
        and meta["b_paths"] * meta["s_paths"] == meta["evaluated"],
        "网格规模不符",
    )
    return rep, exit_id


def collect_records(file, index, expected):
    req = sorted(set(index))
    found = {}
    lo = 0
    for i in range(file.num_row_groups):
        hi = lo + file.metadata.row_group(i).num_rows
        pos = [v for v in req if lo <= v < hi]
        if pos:
            block = file.read_row_group(i, use_threads=False)
            for v in pos:
                found[v] = block.slice(v - lo, 1).to_pylist()[0]
        lo = hi
    require(
        lo == expected == file.metadata.num_rows and len(req) == len(found),
        "压缩明细行或坐标丢失",
    )
    return [found[z] for z in index]


def inspect(a, mode, grid, b, s, extra, generator):
    slug = f"{grid}_{a.book}_{mode}"
    folder = (extensions.ROOT if extra else search.GRID) / slug
    meta = json.loads((folder / "done.json").read_bytes())
    x = inside.tape(a, mode, stock=True)
    require(
        meta["mode"] == mode and meta["grid"] == grid and meta["book"] == a.book,
        "目录与清单冲突",
    )
    rep, exit_id = validate_map(folder, b, s, meta)
    w = pd.read_csv(folder / "winners.csv")
    if extra:
        storage = folder / "families.parquet"
        f = pd.read_parquet(storage)
        q = f[f.choice == "full"]
        require(
            len(q) == np.prod(ds.DIMS)
            and q.total.sum() == meta["count"]
            and all(
                q[j].sum() == meta[k]
                for j, k in zip(summarize.COUNTS, ds.SIDES, strict=True)
            ),
            "扩展分组总计不符",
        )
        aliases = []
        for row in f.iloc[generator.choice(len(f), 6, replace=False)].itertuples():
            bi = int(generator.choice(np.flatnonzero(rep == rep[row.buy_id])))
            si = int(generator.choice(np.flatnonzero(exit_id == exit_id[row.sell_id])))
            aliases.append({**row._asdict(), "buy_id": bi, "sell_id": si})
    else:
        storage = folder / "results.parquet"
        file = pq.ParquetFile(storage)
        bi = np.r_[0, len(b) - 1, generator.integers(0, len(b), 5)]
        si = np.r_[len(s) - 1, 0, generator.integers(0, len(s), 5)]
        bpos = np.searchsorted(np.unique(rep), rep[bi])
        spos = np.searchsorted(np.unique(exit_id), exit_id[si])
        positions = bpos * meta["s_paths"] + spos
        aliases = collect_records(file, positions, meta["evaluated"])
        for i, z in enumerate(aliases):
            require(
                (z["buy_id"], z["sell_id"]) == (rep[bi[i]], exit_id[si[i]]),
                "明细索引不匹配",
            )
            z.update(buy_id=bi[i], sell_id=si[i])
    points = pd.concat([w, pd.DataFrame(aliases)], ignore_index=True)
    buys, sells = b[points.buy_id.to_numpy(int)], s[points.sell_id.to_numpy(int)]
    data, _ = summarize.evaluate(x, buys, sells)
    delta = np.abs(data - points[list(kernel.FIELDS)].to_numpy(float))
    require(delta.max() < 1.0e-9, "原始坐标复算不符 " + slug)
    for ix in (0, len(points) - 1):
        h, o = audit.trace(x, buys[ix], sells[ix])
        audit.verify_summary(data[ix], h, o)
    return dict(
        slug=slug,
        storage=storage.name,
        sha256=digest(storage),
        bytes=storage.stat().st_size,
        nominal=meta["count"],
        compressed=meta["evaluated"],
        sampled=len(points),
        daily=2,
        max_error=delta.max(),
    )


def roles():
    rows = []
    for m in CORE:
        for i in range(len(role_axes.BOOK_GRID)):
            path = role_axes.DEST / f"{m}_{i}.npy"
            values = np.load(path, mmap_mode="r")
            wanted = (
                len(role_axes.AGES),
                len(role_axes.TRIGGERS),
                len(role_axes.BUY),
                len(role_axes.SELL),
                10,
            )
            require(
                values.shape == wanted
                and np.isfinite(values).all()
                and (values[:, :, :, :, 0] > 0).all(),
                "角色数组缺失",
            )
            rows.append(
                dict(mode=m, book=i, sha256=digest(path), coordinates=values.size // 10)
            )
    csv("role_integrity.csv", pd.DataFrame(rows))


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=("main", "extra"))
    opt = cli.parse_args()
    extra = opt.task == "extra"
    check()
    a = events.assets()
    gen = np.random.default_rng(20261215)
    q = []
    for book in search.BOOKS:
        events.with_book(a, book)
        for grid in ("strategy",) if extra else ("strategy", "stock"):
            b, s = design.grid(grid)
            modes = (
                extensions.EXTRA
                if extra
                else (extensions.MAIN if grid == "strategy" else CORE)
            )
            for mode in modes:
                q.append(inspect(a, mode, grid, b, s, extra, gen))
                print(opt.task, len(q), q[-1]["slug"], q[-1]["max_error"], flush=True)
    expected = 3 * len(extensions.EXTRA) if extra else 42
    df = pd.DataFrame(q)
    require(len(df) == df.slug.nunique() == expected, "结果目录不全")
    if not extra:
        roles()
    csv("integrity_" + opt.task + ".csv", df)
    result = dict(
        task=opt.task,
        blocks=len(df),
        nominal=int(df.nominal.sum()),
        computed=int(df.compressed.sum()),
        sampled=int(df.sampled.sum()),
        traces=int(df.daily.sum()),
        max_error=float(df.max_error.max()),
        bytes=int(df.bytes.sum()),
    )
    save("integrity_" + opt.task + ".json", result)
    print(result, flush=True)


if __name__ == "__main__":
    main()
