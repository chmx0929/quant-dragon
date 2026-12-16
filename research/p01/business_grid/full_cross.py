"""完整交叉八项个股门槛和策略参数；只留分组极值和精确计数，支持校验后断点恢复。"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import product
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange

from . import design, events, kernel, search
from .joint import Device, Runner
from .settings import OUT, SIDE, check, require

STOCKS = list(product(*design.STOCK_AXES.values()))
DEFAULT = STOCKS.index(design.STOCK0)
FOLDER = OUT / "cross"


@njit(cache=True, parallel=True, nogil=True)
def build_paths(buys, args, begin, remap):
    stop = args[9]
    out = np.empty((len(buys), stop + 1 - begin), np.int16)
    hashes = np.empty(len(buys), np.uint64)
    for i in prange(len(buys)):
        plan = events.plan_one(buys[i], *args)
        row = events.next_fill(buys[i], plan, args[5], args[6], args[7], stop, begin)
        code = np.uint64(14695981039346656037)
        for k in range(len(row)):
            v = remap[row[k]]
            out[i, k] = v
            code = (code ^ np.uint64(v + 2)) * np.uint64(1099511628211)
        hashes[i] = code
    return out, hashes


@njit(cache=True, parallel=True, nogil=True)
def subset(paths, first, inv):
    fail = np.zeros(len(paths), np.uint8)
    subset = np.empty((len(first), paths.shape[1]), np.int16)
    for i in prange(len(paths)):
        r = first[inv[i]]
        if i == r:
            subset[inv[i]] = paths[i]
        else:
            for j in range(paths.shape[1]):
                if paths[i, j] != paths[r, j]:
                    fail[i] = 1
                    break
    return subset, fail.sum()


def eligible(matrix, stock):
    ma, cross, vol, amt, cap, tail, sent, limit = stock
    return (
        ((matrix[:, 0].astype(int) & (1 << ma)) > 0)
        & ((matrix[:, 1].astype(int) & (1 << cross)) > 0)
        & (matrix[:, 2] > vol)
        & (matrix[:, 3] >= amt)
        & (matrix[:, 4] <= cap)
        & (matrix[:, 5] <= tail)
        & (matrix[:, 6] >= sent)
        & (matrix[:, 7] >= limit)
    )


def paths(x, b, stock, remap):
    args = list(x.buy_args)
    keep = eligible(args[8], stock)
    args[2] = np.stack([ix[keep[ix]] for ix in args[2]])
    args[10] = False
    raw, hashes = build_paths(b, tuple(args), x.a.begin, remap)
    _, first, inv, counts = np.unique(
        hashes, return_index=True, return_inverse=True, return_counts=True
    )
    data, err = subset(raw, first, inv)
    require(not err, "入场压缩哈希冲突")
    return data, first, counts


def catalog(x, s):
    a = x.a
    gaps = x.buy_args[6]
    eids = np.flatnonzero(
        ((gaps < 950) & ((x.signals[:, 0, None] + np.arange(3) + 1) < a.stop)).ravel()
    ).astype(np.int32)
    remap = np.full(gaps.size + 1, -1, np.int32)
    remap[eids] = np.arange(len(eids), dtype=np.int32)
    require(
        len(eids) < 32767 and np.isfinite(x.df["tail"]).all(), "事件编号溢出或分钟缺失"
    )
    all_dates = kernel.end_dates(s, eids, events.exit_args(x))
    require(all_dates.min() >= 0, "退出计算越界")
    dates, sidx, sinv = kernel.unique_rows([all_dates])
    dates = np.ascontiguousarray(dates.T)
    ids, curves = kernel.table(
        dates, eids, x.signals, a.p.mark, a.p.aopen, SIDE, a.stop, a.cuts, a.begin
    )
    return (
        remap,
        sidx,
        np.bincount(sinv),
        (None, dates, ids, curves, a.begin, a.stop, a.cuts),
    )


def verify_reference(devresult, comp, bid, sid, weights):
    expected = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"].to_dict()
    for j in (0, len(bid) // 2, len(bid) - 1):
        outcomes = kernel.batch(comp[0][j : j + 1], *comp[1:])[0]
        totals = np.zeros(3, np.int64)
        for k, v in enumerate(search.scores(outcomes, expected)):
            win = int(np.argmax(v))
            if np.isfinite(v[win]):
                value = devresult[j, k * 2]
                if search.NAMES[k] == "balanced":
                    value = np.log(value)
                require(
                    abs(value - v[win]) < 1e-9 and int(devresult[j, k * 2 + 1]) == win,
                    "GPU 和 CPU 极值不同",
                )
            else:
                require(devresult[j, k * 2 + 1] == -1, "无合格应为空")
            if k == 4:
                totals[0] = weights[np.isfinite(v)].sum()
            elif k == 1:
                totals[1] = weights[np.isfinite(v)].sum()
            elif k == 0:
                totals[2] = weights[v > expected["equity"] + 1e-10].sum()
        require(np.array_equal(totals, devresult[j, 10:]), "计数错误")


def summarize(index, result, bid, sid, counts, total):
    out = {
        "stock_id": index,
        "paths": len(bid),
        "evaluated": len(bid) * len(sid),
        "total": total,
    }
    for i, name in enumerate(search.NAMES):
        best = result[:, 2 * i].max()
        winners = np.flatnonzero(result[:, 2 * i] == best)
        pos = winners[bid[winners].argmin()]
        rank = int(result[pos, 2 * i + 1])
        if rank < 0:
            out[name] = None
            continue
        if name == "balanced":
            best = np.log(best)
        out[name] = [float(best), int(bid[pos]), int(sid[rank])]
    out["counts"] = (result[:, 10:].T @ counts).astype(int).tolist()
    return out


def grid_hash(x, b, s):
    from . import peers, relevance

    key = sha256()
    for path in [
        *map(
            Path,
            [
                __file__,
                events.__file__,
                kernel.__file__,
                design.__file__,
                peers.__file__,
                relevance.__file__,
            ],
        ),
        Path(__file__).with_name("cross.cu"),
    ]:
        key.update(path.read_bytes().replace(b"\r\n", b"\n"))
    for k in (
        b,
        s,
        x.signals,
        x.ordinary,
        x.flags,
        *[v for v in x.buy_args if isinstance(v, np.ndarray)],
    ):
        key.update(k.tobytes())
    return key.hexdigest()


def append(path, row):
    with path.open("a", encoding="utf8") as stream:
        stream.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")


def process(a, dev, mode, limit=0):
    start = perf_counter()
    x = events.tape(a, mode, stock=True)
    b, s = design.grid("strategy")
    require(np.isfinite(x.df["tail"]).all(), "不支持遗漏尾盘")
    folder = FOLDER / (a.book + "_" + mode)
    folder.mkdir(parents=True, exist_ok=True)
    key = grid_hash(x, b, s)
    path = folder / "leaders.jsonl"
    complete = {}
    if path.exists():
        for line in path.read_text(encoding="utf8").splitlines():
            row = json.loads(line)
            require(row["version"] == key, "网格变化，请使用新实验目录")
            complete[row["stock_id"]] = row
    order = [DEFAULT, *[i for i in range(len(STOCKS)) if i != DEFAULT]]
    if limit:
        order = order[:limit]
    todo = [i for i in order if i not in complete]
    if not todo:
        return
    remap, sid, w, comp = catalog(x, s)
    runner = Runner(dev, comp, w, maxbatch=2048)
    print(
        a.book,
        mode,
        "stocks",
        len(order),
        "todo",
        len(todo),
        "exit profiles",
        len(sid),
        flush=True,
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(paths, x, b, STOCKS[todo[0]], remap)
        for k, index in enumerate(todo):
            nxt, bid, counts = pending.result()
            if k + 1 < len(todo):
                pending = pool.submit(paths, x, b, STOCKS[todo[k + 1]], remap)
            result = runner.evaluate(nxt)
            row = summarize(index, result, bid, sid, counts, len(b) * len(s))
            row["version"] = key
            if k == 0 or index % 100 == 0 or k == len(todo) - 1:
                verify_reference(result, (nxt, *comp[1:]), bid, sid, w)
            if index == DEFAULT:
                # 默认个股条件与完整逐行网格对齐，包括平手次序和全部门槛。
                src = search.GRID / f"strategy_{a.book}_{mode}"
                if (src / "done.json").exists():
                    meta = json.loads((src / "done.json").read_bytes())
                    require(
                        row["counts"]
                        == [meta[f] for f in ("dominant", "training", "better")],
                        "坐标计数不一致",
                    )
                    for r in pd.read_csv(src / "winners.csv").itertuples():
                        score, bi, si = row[r.choice]
                        require(
                            abs(r.score - score) < 1e-8
                            and bi == r.buy_id
                            and si == r.sell_id,
                            "默认网格核对失败",
                        )
            append(path, row)
            if k < 3 or (k + 1) % 50 == 0:
                print(
                    mode,
                    k + 1,
                    len(todo),
                    index,
                    len(bid),
                    row["full"],
                    round(perf_counter() - start, 2),
                    flush=True,
                )
    dev.release()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--mode", nargs="+", choices=("joint", "online"), default=("joint", "online")
    )
    ap.add_argument("--limit", type=int, default=0)
    opt = ap.parse_args()
    check()
    a = events.assets()
    events.with_book(a, "base")
    dev = Device()
    try:
        for mode in opt.mode:
            process(a, dev, mode, opt.limit)
    finally:
        dev.close()


if __name__ == "__main__":
    main()
