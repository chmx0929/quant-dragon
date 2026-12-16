"""两侧分别成交和逐日估值，最后按同一个股条件、买点和卖点坐标还原配对统计。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from . import by_strategy as ds, cuda_driver, design, events, full_cross as fc
from . import annual, kernel, pairwise, replay
from .settings import OUT, check, require

INDICES = (*range(13), 16, 17)
COLUMNS = [pairwise.INDICATORS[k] for k in INDICES]
ROOT = OUT / "paired_cross"
CUDA = Path(__file__).with_name("compare.cu")
WIDTH = 500


def slices(boundaries, width=WIDTH):
    a = 0
    while a + 1 < len(boundaries):
        b = a + 1
        require(boundaries[b] - boundaries[a] <= width, "卖点组超过显存分块")
        while b + 1 < len(boundaries) and boundaries[b + 1] - boundaries[a] <= width:
            b += 1
        yield a, b
        a = b


class Device(cuda_driver.Device):
    def compile(self, source):
        super().compile(CUDA.read_bytes())


class Branch:
    def __init__(self, device, a, b, s, mode, parts, digest):
        self.device = device
        self.x = events.tape(a, mode, stock=True)
        self.buys = b
        self.remap, _, _, self.comp = fc.catalog(self.x, s)
        _, dates, ids, curves, begin, stop, cuts = self.comp
        self.days = stop - begin + 1
        self.cuts = cuts - begin
        self.m = dates.shape[1]
        last = np.full(len(curves), -1, np.int32)
        last[ids] = dates - begin
        require(
            (last >= 0).all() and self.days <= 1536 and self.days < 65535,
            "配对日历错误",
        )
        self.common = [device.put(z) for z in (ids, curves, last)]
        self.path = device.alloc(len(b) * self.days * 2)
        self.inv = device.alloc(len(b) * 4)
        self.output = device.alloc(len(b) * WIDTH * 40)
        live = np.flatnonzero(self.remap[:-1] >= 0).astype(np.int32)
        raw = kernel.end_dates(s, live, events.exit_args(self.x))
        reduced, sid, self.sinv = kernel.unique_rows([raw])
        require(np.array_equal(reduced.T, dates), "配对卖点未对齐")
        self.select = annual.Selector(self, live, sid, digest)
        digest.update(fc.grid_hash(self.x, b, s).encode())
        for z in (self.remap, self.sinv, ids, curves, last, self.cuts):
            digest.update(memoryview(z).cast("B"))
        self.packs = []
        for subset in parts:
            keys, mapping = np.unique(self.sinv[subset], return_inverse=True)
            self.packs.append(
                (
                    device.put(keys.astype(np.int32)),
                    device.put(mapping.astype(np.int32)),
                    len(keys),
                )
            )

    def load(self, stock):
        paths, first, _, inv = ds.paths(self.x, self.buys, stock, self.remap)
        return paths, inv, first

    def copy(self, paths, inv, first):
        require(len(paths) == len(first), "配对路径编号缺失")
        self.device.put(paths, self.path)
        self.device.put(inv, self.inv)
        self.rows = len(paths)

    def cells(self, idx):
        cols, inv, width = self.packs[idx]
        self.device.run(
            "paired_account",
            (self.rows, 1, 1),
            (256, 1, 1),
            self.path,
            *self.common,
            cols,
            self.output,
            self.days,
            *self.cuts,
            self.m,
            width,
            *self.select.args,
            int(idx == 0),
        )
        return (self.output, self.inv, inv), width

    def subset(self, item, span):
        paths, inv, _ = item
        rows, remap = np.unique(inv[span], return_inverse=True)
        data = kernel.batch(paths[rows], *self.comp[1:])
        return data, remap, self.sinv


class Compare:
    def __init__(self, device, a, mode):
        self.device = device
        b, s = design.grid("strategy")
        self.b = b
        self.names = ("online", mode)
        self.start, self.stop, self.flat = ds.categories(b, s)
        self.layout = list(slices(self.stop))
        parts = [self.flat[self.stop[i] : self.stop[j]] for i, j in self.layout]
        require(np.array_equal(np.concatenate(parts), self.flat), "卖点切分错误")
        self.entries = device.put(self.start)
        self.exits = [
            device.put(np.asarray(self.stop[i : j + 1] - self.stop[i], np.int32))
            for i, j in self.layout
        ]
        digest = sha256(CUDA.read_bytes())
        digest.update(Path(__file__).read_bytes())
        self.branches = [Branch(device, a, b, s, m, parts, digest) for m in self.names]
        self.grid = np.zeros((*ds.DIMS, len(COLUMNS)), np.int32)
        self.gpu = device.alloc(self.grid.nbytes)
        self.expected = np.diff(self.start)[:, None].astype(np.int64) * np.diff(
            self.stop
        )
        self.digest = digest.hexdigest()
        self.default = pd.read_parquet(
            OUT / "paired_detail.parquet", filters=[("mode", "=", mode)]
        )
        require(
            np.array_equal(
                self.default[["pool", "gate", "legacy"]].to_numpy(),
                np.repeat(b[self.start[:-1]][:, [0, 1, 6]], ds.DIMS[1], axis=0),
            )
            and np.array_equal(
                self.default.sell, np.tile(np.arange(ds.DIMS[1]), ds.DIMS[0])
            ),
            "配对行顺序错误",
        )
        print(
            mode,
            "paired",
            self.layout,
            "unique exits",
            [z.m for z in self.branches],
            flush=True,
        )

    def paths(self, i):
        return [z.load(fc.STOCKS[i]) for z in self.branches]

    def evaluate(self, items):
        for z, item in zip(self.branches, items, strict=True):
            z.copy(*item)
        for k, (a, b) in enumerate(self.layout):
            left, lw = self.branches[0].cells(k)
            right, rw = self.branches[1].cells(k)
            self.device.run(
                "paired_count",
                (ds.DIMS[0], b - a, 1),
                (256, 1, 1),
                *left,
                *right,
                self.entries,
                self.exits[k],
                self.gpu,
                lw,
                rw,
                a,
                ds.DIMS[1],
            )
        self.device.get(self.grid, self.gpu)
        verify_counts(self.grid, self.expected)

    def verify(self, items, i):
        if i == fc.DEFAULT:
            expect = self.default[COLUMNS].to_numpy(np.int64).reshape(self.grid.shape)
            require(np.array_equal(expect, self.grid), "原始 366002000 个坐标配对不符")
        # 每个抽查个股条件重新用 CPU 跑一个完整入场组与所有卖点。
        pos = (i * 113 + 7) % ds.DIMS[0]
        begin, end = self.start[pos : pos + 2]
        left, right = [
            z.subset(item, slice(begin, end))
            for z, item in zip(self.branches, items, strict=True)
        ]
        cpu = pairwise.versus(
            *left, *right, np.array([0, end - begin], np.int32), self.stop, self.flat
        )
        require(np.array_equal(cpu[0][:, INDICES], self.grid[pos]), "整组配对统计不符")
        return int(end - begin) * int(self.stop[-1])


def verify_counts(stats, expected):
    require(
        np.array_equal(stats[:, :, 0], expected)
        and (stats >= 0).all()
        and (stats <= expected[:, :, None]).all(),
        "配对覆盖错误",
    )
    require(
        (stats[:, :, 1] + stats[:, :, 2] <= expected).all()
        and (stats[:, :, 7] <= stats[:, :, 5]).all()
        and (stats[:, :, 7] <= stats[:, :, 6]).all()
        and (stats[:, :, 9] <= stats[:, :, 8]).all()
        and (stats[:, :, 11] <= stats[:, :, 10]).all()
        and (stats[:, :, 13] <= stats[:, :, 8]).all()
        and (stats[:, :, 14] <= stats[:, :, 6]).all(),
        "配对子集错误",
    )


def aggregate(root, engine, family, stocks):
    verify_counts(family, engine.expected * len(fc.STOCKS))
    require(
        np.array_equal(stocks.sum(axis=0), family.sum(axis=(0, 1)))
        and (stocks[:, 0] == 366002000).all(),
        "配对和不匹配",
    )
    df = engine.default[["mode", "pool", "gate", "legacy", "sell"]].copy()
    df[COLUMNS] = family.reshape(-1, len(COLUMNS))
    df.to_parquet(root / "detail.parquet", index=False)
    by_stock = (
        pd.DataFrame(fc.STOCKS, columns=list(design.STOCK_AXES))
        .rename_axis("stock_id")
        .reset_index()
    )
    by_stock[COLUMNS] = stocks
    replay.persist(root, "stocks", by_stock)
    for key, axes in (
        ("totals", ["mode"]),
        ("strategies", ["mode", "legacy", "gate", "sell"]),
        ("pools", ["mode", "pool"]),
    ):
        replay.persist(root, key, df.groupby(axes)[COLUMNS].sum().reset_index())


def compute(a, mode, limit):
    device = Device()
    tic = perf_counter()
    root = ROOT / mode
    if not limit:
        root.mkdir(parents=True, exist_ok=True)
    try:
        e = Compare(device, a, mode)
        family = np.zeros_like(e.grid, dtype=np.int64)
        rows = np.zeros((len(fc.STOCKS), len(COLUMNS)), np.int64)
        yearly = np.full((2, len(fc.STOCKS), 4, 3), -1.0, float)
        order = [fc.DEFAULT, *[i for i in range(len(rows)) if i != fc.DEFAULT]]
        if limit:
            order = (
                [fc.DEFAULT, 0, 4000, 1234, 6525, 300, 5154]
                + [
                    i
                    for i in order
                    if i not in (fc.DEFAULT, 0, 4000, 1234, 6525, 300, 5154)
                ]
            )[:limit]
        offset = checked = 0
        checkpoint = root / "state.npz"
        if checkpoint.exists() and not limit:
            with np.load(checkpoint) as state:
                require(state["version"].item() == e.digest, "配对来源已改变")
                offset = int(state["offset"])
                checked = int(state["checked"])
                rows[:] = state["rows"]
                family[:] = state["family"]
                yearly[:] = state["yearly"]
                require(
                    np.array_equal(rows[order[:offset], 0], np.full(offset, 366002000)),
                    "配对断点损坏",
                )
        with ThreadPoolExecutor(max_workers=1) as pool:
            if offset < len(order):
                future = pool.submit(e.paths, order[offset])
            for k in range(offset, len(order)):
                i = order[k]
                item = future.result()
                if k + 1 < len(order):
                    future = pool.submit(e.paths, order[k + 1])
                e.evaluate(item)
                for j, branch in enumerate(e.branches):
                    yearly[j, i] = branch.select.read(
                        device, i, item[j], limit or k % 50 in (0, 49)
                    )
                if limit or k % 50 in (0, 49):
                    checked += e.verify(item, i)
                rows[i] = e.grid.sum(axis=(0, 1))
                family += e.grid
                if k < 4 or (k + 1) % 50 == 0 or k + 1 == len(order) or limit:
                    print(
                        mode,
                        k + 1,
                        len(order),
                        i,
                        rows[i, :3],
                        checked,
                        round(perf_counter() - tic, 2),
                        flush=True,
                    )
                if not limit and ((k + 1) % 50 == 0 or k + 1 == len(order)):
                    tmp = root / "state.tmp.npz"
                    np.savez_compressed(
                        tmp,
                        version=e.digest,
                        offset=k + 1,
                        rows=rows,
                        family=family,
                        yearly=yearly,
                        checked=checked,
                    )
                    tmp.replace(checkpoint)
        if not limit:
            aggregate(root, e, family, rows)
            annual.profile(yearly, e.names, root)
    finally:
        device.close()


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--mode", choices=("joint_fin", "joint"), default="joint_fin")
    cli.add_argument("--limit", type=int, default=0)
    args = cli.parse_args()
    check()
    a = events.assets()
    events.with_book(a, "base")
    compute(a, args.mode, args.limit)


if __name__ == "__main__":
    main()
