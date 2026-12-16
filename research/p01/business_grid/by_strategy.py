"""超大网格按候选池、买点、卖点保留全部策略族的极值、条件计数和复算坐标。"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from . import design, events, full_cross as fc, kernel, search
from .attribution import CORE
from .settings import OUT, check, require

LAYERS = OUT / "by_strategy"
CHUNK = 50
SIDES = ("dominant", "training", "better")
SENTINELS = np.array([-1.0, -1.0, -1.0e9, -1.0, -1.0])
DIMS = (14 * (len(design.GATES) + len(design.LEGACY)), len(design.SELLS))


def categories(b, s):
    key = b[:, [0, 1, 6]].astype(np.int32)
    offsets = np.r_[
        0, np.flatnonzero((key[1:] != key[:-1]).any(axis=1)) + 1, len(b)
    ].astype(np.int32)
    sell_ids = np.argsort(s[:, 0], kind="stable").astype(np.int32)
    boundaries = np.r_[0, np.cumsum(np.bincount(s[:, 0]))].astype(np.int32)
    require(
        (len(offsets) - 1, len(boundaries) - 1) == DIMS
        and len(np.unique(key, axis=0)) == DIMS[0],
        "策略轴与参数表不符",
    )
    return offsets, boundaries, sell_ids


def paths(x, b, stock, remap):
    args = list(x.buy_args)
    keep = fc.eligible(args[8], stock)
    args[2] = np.stack([ix[keep[ix]] for ix in args[2]])
    args[10] = False
    raw, hashes = fc.build_paths(b, tuple(args), x.a.begin, remap)
    _, first, inv, counts = np.unique(
        hashes, return_index=True, return_inverse=True, return_counts=True
    )
    data, err = fc.subset(raw, first, inv)
    require(
        not err and np.array_equal(np.arange(len(first)), inv[first]), "路径映射异常"
    )
    return data, first, counts, inv.astype(np.int32)


class StrategyDevice(fc.Device):
    def compile(self, source):
        extra = Path(__file__).with_name("detail.cu").read_bytes()
        super().compile(b"#define BY_STRATEGY\n" + source + b"\n" + extra)


class ByStrategy(fc.Runner):
    def __init__(self, dev, comp, w, b, s, sinv):
        super().__init__(dev, comp, w, maxbatch=2048)
        d = dev
        enter, leave, flat = categories(b, s)
        self.shape = DIMS
        self.entries = d.put(enter)
        self.inverse = d.alloc(len(b) * 4)
        self.grouping = (d.put(leave), d.put(sinv[flat]), d.put(flat))
        self.block = d.alloc(self.batch * self.m * 5 * 8)
        n = len(b) * DIMS[1]
        self.quotes = [d.alloc(n * k) for k in (40, 20, 12)]
        self.scores = np.zeros((*DIMS, 5))
        self.buy = np.zeros_like(self.scores, dtype=np.int32)
        self.sell = np.zeros_like(self.buy)
        self.counts = np.zeros((*DIMS, 3), np.int32)
        self.arrays = [self.scores, self.buy, self.sell, self.counts]
        self.result = [d.alloc(z.nbytes) for z in self.arrays]

    def evaluate(self, paths, inv):
        d = self.dev
        raw = np.empty((len(paths), 13))
        for i in range(0, len(paths), self.batch):
            block = paths[i : i + self.batch]
            d.put(block, self.path)
            d.run(
                "replay",
                (len(block), 1, 1),
                (self.threads, 1, 1),
                self.path,
                *self.args,
                self.out,
                self.block,
                len(block),
                self.m,
                self.days,
                *self.cuts,
            )
            d.run(
                "by_exit",
                ((len(block) * DIMS[1] + 7) // 8, 1, 1),
                (256, 1, 1),
                self.block,
                *self.grouping,
                *self.quotes,
                len(block),
                self.m,
                i,
                DIMS[1],
            )
            d.get(raw[i : i + len(block)], self.out)
        d.put(inv, self.inverse)
        d.run(
            "by_entry",
            ((DIMS[0] * DIMS[1] + 7) // 8, 1, 1),
            (256, 1, 1),
            *self.quotes,
            self.entries,
            self.inverse,
            *self.result,
            *DIMS,
        )
        for target, source in zip(self.arrays, self.result, strict=True):
            d.get(target, source)
        return raw

    def verify(self, record):
        require(
            self.counts.sum(axis=(0, 1)).tolist() == record["counts"],
            "分策略计数不闭合",
        )
        for k, name in enumerate(search.NAMES):
            data = self.scores[:, :, k]
            v = data.max()
            if record[name] is None:
                require(v == SENTINELS[k], "无可选参数时应留空")
                continue
            leaders = data == v
            buy = int(self.buy[:, :, k][leaders].min())
            sell = int(self.sell[:, :, k][leaders & (self.buy[:, :, k] == buy)].min())
            score, bi, si = record[name]
            require(
                abs((np.log(v) if name == "balanced" else v) - score) < 1.0e-10
                and (buy, sell) == (bi, si),
                f"分项最优与总最优不符 {name}",
            )


def empty():
    return dict(
        score=np.broadcast_to(SENTINELS, (*DIMS, 5)).copy(),
        buy=np.full((*DIMS, 5), -1, np.int32),
        sell=np.full((*DIMS, 5), -1, np.int32),
        stock=np.full((*DIMS, 5), -1, np.int32),
        counts=np.zeros((*DIMS, 3), np.int64),
    )


def collect(best, score, buy, sell, stock, counts):
    mask = score > best["score"]
    if np.isscalar(stock):
        mask |= (score == best["score"]) & (stock < best["stock"])
    else:
        mask |= (score == best["score"]) & (stock < best["stock"]) & (stock >= 0)
    best["score"][mask] = score[mask]
    best["buy"][mask] = buy[mask]
    best["sell"][mask] = sell[mask]
    best["stock"][mask] = stock if np.isscalar(stock) else stock[mask]
    best["counts"] += counts


def save_part(path, version, lines, table):
    temp = path.with_suffix(".tmp.npz")
    np.savez_compressed(
        temp, version=version, lines=json.dumps(lines, allow_nan=False), **table
    )
    temp.replace(path)


def read_part(path, version=None):
    with np.load(path, allow_pickle=False) as d:
        if version is not None:
            require(d["version"].item() == version, "分块版本不匹配")
        return json.loads(d["lines"].item()), {
            k: d[k] for k in ("score", "buy", "sell", "stock", "counts")
        }


def reference(folder):
    prev = {}
    path = folder / "leaders.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf8").splitlines():
            if not line.endswith("}"):
                continue
            r = json.loads(line)
            prev[r["stock_id"]] = r
    return prev


def verify_control(mode, row):
    folder = search.GRID / f"strategy_base_{mode}"
    if not (folder / "done.json").exists():
        return False
    meta = json.loads((folder / "done.json").read_bytes())
    require([meta[k] for k in SIDES] == row["counts"], "默认坐标完整计数不符")
    for r in pd.read_csv(folder / "winners.csv").itertuples():
        s, bi, si = row[r.choice]
        require(
            abs(s - r.score) < 1.0e-9 and r.buy_id == bi and r.sell_id == si,
            "默认坐标最优不符",
        )
    return True


def load_complete(mode):
    root = LAYERS / mode
    meta = json.loads((root / "summary.json").read_bytes())
    whole = empty()
    records = []
    for key in meta["parts"]:
        rows, part = read_part(root / key, meta["version"])
        records.extend(rows)
        collect(whole, **part)
    return whole, records, meta


def process(a, dev, mode, limit=0):
    start = perf_counter()
    x = events.tape(a, mode, stock=True)
    b, s = design.grid("strategy")
    order = [fc.DEFAULT, *[i for i in range(len(fc.STOCKS)) if i != fc.DEFAULT]]
    if limit:
        order = order[:limit]
    folder = LAYERS / mode if not limit else LAYERS / ("inspection_" + mode)
    folder.mkdir(exist_ok=True, parents=True)
    prior = reference(fc.FOLDER / ("base_" + mode))
    remap, sid, w, comp = fc.catalog(x, s)
    idx = np.flatnonzero(remap[:-1] >= 0).astype(np.int32)
    dates = kernel.end_dates(s, idx, events.exit_args(x))
    _, sid2, inverse = kernel.unique_rows([dates])
    require(
        np.array_equal(sid, sid2) and np.array_equal(w, np.bincount(inverse)),
        "退出路径映射偏差",
    )
    digest = sha256(fc.grid_hash(x, b, s).encode())
    for path in (Path(__file__), Path(__file__).with_name("detail.cu")):
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    for z in (remap, sid, w, inverse, *comp[1:4], comp[-1]):
        digest.update(z.tobytes())
    version = digest.hexdigest()
    runner = ByStrategy(dev, comp, w, b, s, inverse)
    partnames = []
    done = []
    total = empty()
    print(
        mode,
        len(order),
        "buy rules",
        DIMS[0],
        "sell rules",
        DIMS[1],
        "exit paths",
        len(w),
        "checkpoints",
        len(prior),
        flush=True,
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        for page in range(0, len(order), CHUNK):
            name = f"part_{page:04d}.npz"
            path = folder / name
            partnames.append(name)
            picks = order[page : page + CHUNK]
            if path.is_file() and not limit:
                records, table = read_part(path, version)
                require([r["stock_id"] for r in records] == picks, "断点坐标错误")
            else:
                records = []
                table = empty()
                future = pool.submit(paths, x, b, fc.STOCKS[picks[0]], remap)
                for h, ident in enumerate(picks):
                    nxt, bid, counts, inv = future.result()
                    if h + 1 < len(picks):
                        future = pool.submit(
                            paths, x, b, fc.STOCKS[picks[h + 1]], remap
                        )
                    outcome = runner.evaluate(nxt, inv)
                    record = fc.summarize(
                        ident, outcome, bid, sid, counts, len(b) * len(s)
                    )
                    runner.verify(record)
                    if ident in prior:
                        r = prior[ident]
                        require(
                            all(record[k] == r[k] for k in record), "原网格基准不符"
                        )
                    if ident == fc.DEFAULT:
                        require(verify_control(mode, record), "缺省网格未完成")
                        save_part(
                            folder / "default.npz",
                            version,
                            [record],
                            dict(
                                score=runner.scores,
                                buy=runner.buy,
                                sell=runner.sell,
                                stock=np.where(runner.buy >= 0, ident, -1),
                                counts=runner.counts,
                            ),
                        )
                    if h == 0 or h == len(picks) - 1:
                        fc.verify_reference(outcome, (nxt, *comp[1:]), bid, sid, w)
                    collect(
                        table,
                        runner.scores,
                        runner.buy,
                        runner.sell,
                        ident,
                        runner.counts,
                    )
                    records.append(record)
                    if page == 0 and h < 3:
                        print(
                            "audit",
                            ident,
                            len(bid),
                            record["full"],
                            record["counts"],
                            round(perf_counter() - start, 2),
                            flush=True,
                        )
                save_part(path, version, records, table)
            done.extend(records)
            collect(total, **table)
            print(
                mode,
                len(done),
                len(order),
                round(total["score"][:, :, 0].max(), 7),
                round(perf_counter() - start, 2),
                flush=True,
            )
    require(
        [r["stock_id"] for r in done] == order
        and np.array_equal(
            np.array([r["counts"] for r in done]).sum(axis=0),
            total["counts"].sum(axis=(0, 1)),
        ),
        "坐标或计数不完整",
    )
    leaders = folder / "leaders.jsonl"
    leaders.write_text(
        "".join(json.dumps(r, allow_nan=False) + "\n" for r in done), encoding="utf8"
    )
    info = dict(
        mode=mode,
        version=version,
        parts=partnames,
        stocks=len(order),
        grid=[len(b), len(s)],
        families=DIMS,
        total=sum(r["total"] for r in done),
        evaluated=sum(r["evaluated"] for r in done),
        counts=total["counts"].sum(axis=(0, 1)).tolist(),
        time=perf_counter() - start,
    )
    (folder / "summary.json").write_text(json.dumps(info, indent=2), encoding="utf8")
    dev.release()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", nargs="+", choices=CORE, default=CORE)
    ap.add_argument("--limit", type=int, default=0)
    opt = ap.parse_args()
    check()
    a = events.assets()
    events.with_book(a, "base")
    dev = StrategyDevice()
    try:
        for mode in opt.modes:
            process(a, dev, mode, opt.limit)
    finally:
        dev.close()


if __name__ == "__main__":
    main()
