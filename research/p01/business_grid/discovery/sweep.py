"""按买方坐标分块穷举，保留每个入口每项目标的完整最优卖方及并列规则。"""

from pathlib import Path
from hashlib import sha256
import argparse
import json
from time import perf_counter
import gc
import numpy as np
import pandas as pd
from numba import njit, prange
from . import recipes, panel, plans, assessment, exits, actions, tradepack, labels
from .common import ROOT, init, table, dump, digest
from ..settings import require
from .. import cuda_driver

HERE = Path(__file__).parent
OBJ = assessment.OBJECTIVES
COUNTS = assessment.COUNTS
G = len(recipes.GAPS)
SHARD = 1024
WIDTH = 512


class Device(cuda_driver.Device):
    def compile(self, _):
        super().compile((HERE / "sweep.cu").read_bytes())


def query(mode, pool, kind="rules"):
    src = plans.DIR if kind == "rules" else ROOT / f"entries_{kind}"
    return src / pool / mode


def config(z, source):
    b = z.b
    version = sha256()
    for path in [
        Path(v.__file__)
        for v in [assessment, exits, tradepack, actions, labels, recipes, panel]
    ] + [Path(__file__), HERE / "sweep.cu"]:
        version.update(path.read_bytes().replace(b"\r\n", b"\n"))
    for part in (source / "status.json", source / "rules.csv", source / "markets.csv"):
        version.update(digest(part).encode())
    for arr in (b.events, b.level, z.gate, *z.data[:-1]):
        version.update(memoryview(np.ascontiguousarray(arr)).cast("B"))
    return version.hexdigest()


@njit(cache=True, parallel=True)
def host(series, level, gate, data, values, picks, counts):
    for r in prange(len(values)):
        base = r // (len(gate) * G)
        m = r // G % len(gate)
        a, b, c = assessment.winner(series[base], gate[m], r % G, level, data)
        values[r] = a
        picks[r] = b
        counts[r] = c


def verify(z, series, values, picks, counts, seed):
    mx = 0.0
    total = len(values)
    slots = [0, G - 1, total - 1, *np.random.default_rng(seed).integers(total, size=4)]
    for pos in slots:
        i = pos // (len(z.cal) * G)
        m = pos // G % len(z.cal)
        score, pick, count = assessment.winner(
            series[i], z.gate[m], pos % G, z.b.level, z.data
        )
        diff = np.abs(score - values[pos]).max()
        mx = max(mx, diff)
        if (
            (picks[pos] != pick).any()
            or (counts[pos] != count).any()
            or not diff < 1e-9
        ):
            raise ValueError(
                f"CPU mismatch at {seed} {pos} {diff} {score} {values[pos]} {pick} {picks[pos]} {count} {counts[pos]}"
            )
    return len(slots), mx


def process(z, dev, folder, n, batch, version):
    b = z.b
    M = len(z.cal)
    N = b.selected.shape[1]
    S = len(b.grid)
    require(
        S <= WIDTH and N <= 1536 and len(OBJ) == 14 and len(COUNTS) == 7, "内核大小越界"
    )
    require(z.gate.shape == (M, N) and b.ids.size < 2**31 - 1, "索引错误")
    for x, kind in zip(
        z.data[:-1], ("i4", "i4", "f8", "f8", "i4", "i4", "i4", "f8", "f8"), strict=True
    ):
        require(
            x.dtype == np.dtype(kind) and x.flags.c_contiguous, "加速器数组类型错误"
        )
    require(b.level.dtype == np.int8 and z.gate.dtype == bool, "买入掩码类型错误")
    require(z.data[6].min() >= -1 and z.data[6].max() < len(z.data[7]), "跨年位置越界")
    require(np.isfinite(z.data[7]).all(), "跨年价格错误")
    if dev:
        fixed = [dev.put(arr) for arr in [b.level, z.gate, *z.data[:-1]]]
        dynamic = dev.alloc(batch * N * 4)
        results = [
            dev.alloc(batch * M * G * m * k)
            for m, k in [(len(OBJ), 8), (len(OBJ), 4), (len(COUNTS), 4)]
        ]
    chunks = []
    totals = np.zeros(len(COUNTS), np.int64)
    top = np.full(len(OBJ), -1.0, np.float64)
    ids = np.full((len(OBJ), 2), -1, np.int64)
    start = perf_counter()
    for lo in range(0, n, SHARD):
        hi = min(n, lo + SHARD)
        stem = folder / f"part_{lo:05}"
        meta = stem.with_suffix(".json")
        file = stem.with_suffix(".parquet")
        if meta.exists():
            info = json.loads(meta.read_bytes())
            require(
                info["version"] == version
                and info["hi"] == hi
                and digest(file) == info["sha256"],
                "分片缓存不一致",
            )
        else:
            size = (hi - lo) * M * G
            values = np.empty((size, len(OBJ)), np.float64)
            picks = np.empty(values.shape, np.int32)
            counts = np.empty((size, len(COUNTS)), np.int32)
            qa = 0
            err = 0.0
            for i in range(lo, hi, batch):
                j = min(hi, i + batch)
                row = tradepack.selected_rows(b, i, j)
                s = slice((i - lo) * M * G, (j - lo) * M * G)
                args = [values[s], picks[s], counts[s]]
                if dev:
                    dev.put(row, dynamic)
                    dev.run(
                        "explore",
                        ((j - i) * M * G, 1, 1),
                        (WIDTH, 1, 1),
                        dynamic,
                        *fixed,
                        z.data[-1],
                        N,
                        M,
                        G,
                        S,
                        *results,
                    )
                    for arr, ptr in zip(args, results, strict=True):
                        dev.get(arr, ptr)
                else:
                    host(row, b.level, z.gate, z.data, *args)
                k, e = verify(z, row, *args, i + 721)
                qa += k * S
                err = max(err, e)
            require(
                (counts[:, -1] == S).all()
                and (counts >= 0).all()
                and (counts <= S).all(),
                "叉乘不完整",
            )
            require(
                np.isfinite(values).all()
                and np.array_equal(picks < 0, values < 0)
                and (picks < S).all(),
                "极值异常",
            )
            pos = values.argmax(axis=0)
            columns = {name: values[:, i] for i, name in enumerate(OBJ)}
            columns.update(
                {
                    name + "_sell": picks[:, i].astype(np.int16)
                    for i, name in enumerate(OBJ)
                }
            )
            columns.update(
                {
                    "n_" + name: counts[:, i].astype(np.int16)
                    for i, name in enumerate(COUNTS)
                }
            )
            table(file, pd.DataFrame(columns, copy=False))
            info = dict(
                version=version,
                lo=lo,
                hi=hi,
                rows=size,
                checks=qa,
                err=err,
                totals=counts.sum(axis=0, dtype=np.int64).tolist(),
                best=values.max(axis=0).tolist(),
                coords=(lo * M * G + pos).tolist(),
                sales=picks[pos, np.arange(len(OBJ))].tolist(),
                sha256=digest(file),
            )
            dump(meta, info)
        chunks.append(info)
        totals += info["totals"]
        for i, v in enumerate(info["best"]):
            if v > top[i]:
                top[i] = v
                ids[i] = info["coords"][i], info["sales"][i]
        print(
            "sweep",
            b.mode,
            hi,
            n,
            "peak",
            round(top[8], 6),
            "dominance",
            totals[3],
            "late",
            totals[4],
            round(perf_counter() - start, 2),
            flush=True,
        )
    winners = []
    for i, obj in enumerate(OBJ):
        t, sell = ids[i]
        if t < 0:
            continue
        entry = t // (M * G)
        m = t // G % M
        gap = t % G
        row = tradepack.selected_rows(b, entry, entry + 1)[0]
        scores, pick, _ = assessment.winner(row, z.gate[m], gap, b.level, z.data)
        require(pick[i] == sell and abs(scores[i] - top[i]) < 1.0e-9, "榜首不一致")
        winners.append(
            dict(
                objective=obj,
                entry=entry,
                market=m,
                cap=gap,
                sell=sell,
                metric=top[i],
                condition=z.cal[m],
                gap=recipes.GAPS[gap],
                flat=t,
            )
        )
    table(folder / "best.csv", pd.DataFrame(winners))
    total = n * M * G * S
    require(
        totals[-1] == total and sum(x["rows"] for x in chunks) == n * M * G,
        "覆盖不完整",
    )
    return dict(
        sets=len(chunks),
        total=total,
        checks=sum(x["checks"] for x in chunks),
        error=max(x["err"] for x in chunks),
        counts=dict(zip(COUNTS, totals.tolist(), strict=True)),
        objectives=list(OBJ),
        entries=n,
        markets=M,
        caps=G,
        exits=S,
        baseline=z.control.vector.tolist(),
        events=z.n,
        curves=len(b.curves),
    )


def run(a, mode, opt):
    tic = perf_counter()
    source = query(mode, opt.pool, opt.kind)
    directory = "sweeps" if not opt.limit else f"smoke_{opt.limit}"
    folder = ROOT / directory / opt.pool / opt.kind / mode
    folder.mkdir(exist_ok=True, parents=True)
    b = tradepack.create(a, mode, opt.pool, source)
    z = assessment.inputs(b, opt.kind in ("model", "learn", "mix"))
    n = min(opt.limit, len(b.selected)) if opt.limit else len(b.selected)
    version = config(z, source)
    table(folder / "sales.csv", b.grid)
    table(folder / "settlement.csv", b.book.settled.log)
    print("config", version, "startup", round(perf_counter() - tic, 2), flush=True)
    dev = Device() if opt.backend == "gpu" else None
    try:
        details = process(z, dev, folder, n, opt.batch, version)
    finally:
        if dev:
            dev.close()
    info = dict(
        kind=opt.kind,
        mode=mode,
        pool=opt.pool,
        version=version,
        backend=opt.backend,
        seconds=perf_counter() - tic,
        **details,
    )
    dump(folder / "status.json", info)
    print(
        "finished",
        mode,
        details["total"],
        details["checks"],
        details["error"],
        round(info["seconds"], 1),
        flush=True,
    )


def cli():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=["cpu", "gpu"], default="gpu")
    parser.add_argument(
        "--pool",
        choices=["all", "pool", "repaired", "repaired_pct", "conservative"],
        default="all",
    )
    parser.add_argument("--modes", nargs="+", default=["priority"], choices=panel.MODES)
    parser.add_argument(
        "--kind", default="rules", choices=["rules", "model", "learn", "mix", "hybrid"]
    )
    parser.add_argument("--batch", type=int, default=96)
    parser.add_argument("--limit", type=int, default=0)
    return parser


def main():
    opt = cli().parse_args()
    init()
    a = panel.assets()
    for mode in opt.modes:
        run(a, mode, opt)
        gc.collect()


if __name__ == "__main__":
    main()
