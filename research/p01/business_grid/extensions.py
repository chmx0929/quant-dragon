"""额外业务、同群强度对照。全买卖网格保留每个策略族的五类最优和精确命中数。"""

import argparse
import json
from time import perf_counter
from unittest.mock import patch

import numpy as np
import pandas as pd

from . import by_strategy as ds, design, events, fin_universe, full_cross as fc
from . import halt, inside, kernel, pairwise, search, summarize
from .settings import OUT, check, csv, require

MAIN = (*search.MAIN_MODES, *fin_universe.CROSS)
EXTRA = tuple(k for k in halt.ACTIVE if k not in MAIN)
ROOT = OUT / "extensions"


def materialize(table, n, evaluated, npath):
    record = dict(
        stock_id=fc.DEFAULT,
        paths=npath,
        evaluated=evaluated,
        total=n,
        counts=table["counts"].sum(axis=(0, 1)).tolist(),
    )
    for j, tag in enumerate(search.NAMES):
        score = table["score"][:, :, j]
        best = score.max()
        if best == ds.SENTINELS[j]:
            record[tag] = None
            continue
        hit = score == best
        bid = int(table["buy"][:, :, j][hit].min())
        sid = int(table["sell"][:, :, j][hit & (table["buy"][:, :, j] == bid)].min())
        record[tag] = [float(np.log(best) if tag == "balanced" else best), bid, sid]
    return record


def compact(a, mode, b, s, benchmark):
    start = perf_counter()
    slug = f"strategy_{a.book}_{mode}"
    folder = ROOT / slug
    folder.mkdir(exist_ok=True, parents=True)
    x = inside.tape(a, mode, stock=False)
    version = fc.grid_hash(x, b, s)
    if (folder / "done.json").is_file():
        previous = json.loads((folder / "done.json").read_bytes())
        require(previous["version"] == version, "扩展网格版本不一致")
        return
    print(slug, len(x.df), flush=True)
    comp, bid, bmap, sid, smap = kernel.compress(x, b, s)
    np.savez_compressed(folder / "maps.npz", buys=bid[bmap], sells=sid[smap])
    entries, leave, flat = ds.categories(b, s)
    score, buy, sell, counts = [], [], [], []
    begin = 0
    evaluated = 0
    while begin < ds.DIMS[0]:
        end = min(
            ds.DIMS[0],
            begin + (4 if begin < len(design.GATES) * len(design.POOLS) else 360),
        )
        delta = entries[begin]
        ids, inv = np.unique(bmap[delta : entries[end]], return_inverse=True)
        result = kernel.batch(comp[0][ids], *comp[1:])
        require(np.isfinite(result).all() and np.all(result[:, :, 0] > 0), "账户无效")
        evaluated += len(ids) * len(sid)
        row = pairwise.matrix(
            result,
            inv,
            smap,
            delta,
            entries[begin : end + 1] - delta,
            leave,
            flat,
            benchmark.equity,
            benchmark.dd,
            benchmark.win,
        )
        for out, y in zip((score, buy, sell, counts), row, strict=True):
            out.append(y)
        del result
        begin = end
    table = {
        k: np.concatenate(blocks)
        for k, blocks in zip(
            ("score", "buy", "sell", "counts"), (score, buy, sell, counts), strict=True
        )
    }
    table["stock"] = np.where(table["buy"] >= 0, fc.DEFAULT, -1)
    record = materialize(table, len(b) * len(s), len(bid) * len(sid), len(bid))
    ds.save_part(folder / "default.npz", version, [record], table)
    q, stocks = summarize.unpack(
        table,
        [record],
        dict(stocks=1, total=record["total"], counts=record["counts"]),
        b,
        s,
    )
    wide = inside.tape(a, mode, stock=True)
    fam, _, best, checked = summarize.checked(wide, q, stocks, b, s)
    search.checksum(x, b, s, best, best)
    best["slug"] = slug
    best.to_csv(folder / "winners.csv", index=False)
    fam.to_parquet(folder / "families.parquet", index=False)
    info = dict(
        grid="strategy",
        slug=slug,
        book=a.book,
        mode=mode,
        version=version,
        signals=len(x.df),
        buy_coords=len(b),
        sell_coords=len(s),
        b_paths=len(bid),
        s_paths=len(sid),
        evaluated=len(bid) * len(sid),
        with_repeats=evaluated,
        checked=checked,
        count=record["total"],
        **dict(zip(ds.SIDES, record["counts"], strict=True)),
        seconds=round(perf_counter() - start, 2),
    )
    stage = folder / "done.tmp"
    stage.write_text(json.dumps(info, indent=2), encoding="utf8")
    stage.replace(folder / "done.json")
    print(
        slug,
        "checked",
        checked,
        "peak",
        record["full"],
        "counts",
        record["counts"],
        info["seconds"],
        flush=True,
    )


def collect():
    info = [json.loads(x.read_bytes()) for x in sorted(ROOT.glob("*/done.json"))]
    require(len(info) > 0, "无扩展结果")
    winners = pd.concat(
        [pd.read_csv(ROOT / r["slug"] / "winners.csv") for r in info], ignore_index=True
    )
    csv("extension_totals.csv", pd.DataFrame(info))
    csv("extension_best.csv", winners)
    print("additional", len(info), sum(z["count"] for z in info), flush=True)


def gpu(a, modes):
    events.with_book(a, "base")
    dev = ds.StrategyDevice()
    try:
        for mode in modes:
            source = search.GRID if mode in MAIN else ROOT
            require(
                (source / f"strategy_base_{mode}" / "done.json").is_file(),
                "缺默认坐标对照",
            )
            with inside.activate(a, mode), patch.object(search, "GRID", source):
                ds.process(a, dev, mode)
            summarize.extract(a, mode)
    finally:
        dev.close()


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=("cpu", "gpu", "collect"))
    cli.add_argument("--modes", nargs="+", choices=halt.ACTIVE)
    cli.add_argument("--books", nargs="+", choices=search.BOOKS, default=search.BOOKS)
    opt = cli.parse_args()
    check()
    if opt.task == "collect":
        collect()
        return
    a = events.assets()
    if opt.task == "gpu":
        require(opt.modes, "明确输入交叉模式")
        gpu(a, opt.modes)
    else:
        b, s = design.grid("strategy")
        benchmark = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"]
        for book in opt.books:
            events.with_book(a, book)
            for mode in opt.modes or EXTRA:
                require(mode in EXTRA, "主网格使用原始压缩账本")
                compact(a, mode, b, s, benchmark)
        collect()


if __name__ == "__main__":
    main()
