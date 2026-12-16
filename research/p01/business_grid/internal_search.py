"""交叉规则内部阈值，按信号时序和出售日期去重，按原始参数还原计数。"""

import argparse
import gc
import json
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    audit,
    by_strategy as ds,
    design,
    events,
    full_cross as fc,
    interior as ext,
)
from . import kernel, replay, search, summarize
from .attribution import CORE
from .settings import OUT, SIDE, check, require

SIZE = 2000


def coordinates():
    blocks = list(ext.buy_blocks())
    buys = np.concatenate(blocks)
    sells = np.array(list(ext.expanded()))
    spec = ext.encoded(sells)
    base_b, base_s = design.grid("strategy")
    require(
        np.array_equal(buys[: len(base_b), : len(design.BUY_COLS)], base_b)
        and np.array_equal(sells[: len(base_s), :6], base_s),
        "原策略顺序偏离",
    )
    require(len({tuple(x) for x in sells}) == len(sells), "重复退出坐标")
    keys, eg = np.unique(buys[:, [6, 0, 1]], axis=0, return_inverse=True)
    require(
        len(keys) == 14 * (len(design.LEGACY) + len(design.GATES) + 1),
        "额外动态上限未完全覆盖",
    )
    return blocks, buys, sells, spec, keys.astype(int), eg.astype(np.int32)


def sell_aliases(inv, cols):
    """每个去重出售路径在每个卖点组内的首个坐标与原始重数。"""
    item = inv.astype(np.int64) * 48 + cols
    val, pos, repeated = np.unique(item, return_index=True, return_counts=True)
    ends = np.r_[0, np.bincount(val // 48).cumsum()]
    return (
        ends.astype(np.int32),
        (val % 48).astype(np.int32),
        pos.astype(np.int32),
        repeated.astype(np.int32),
    )


@njit(cache=True, parallel=True)
def cell(
    nxt,
    dates,
    ids,
    curves,
    begin,
    stop,
    cuts,
    boundaries,
    kind,
    sindex,
    multiplicity,
    reference,
    cutoff,
):
    shape = (len(nxt), 48, 5)
    maxima = np.full(shape, -1.0)
    maxima[:, :, 2] = -1.0e9
    arg = np.full(shape, -1, np.int32)
    counts = np.zeros((len(nxt), 48, 4), np.int64)
    for i in prange(len(nxt)):
        for j in range(dates.shape[1]):
            eq, dd, tr, screen, n, w, ne, _, n25, _ = kernel.metrics(
                nxt[i], dates, ids, curves, j, begin, stop, cuts
            )
            risk = n >= 80 and dd <= cutoff + 1.0e-12
            better = eq > reference + 1.0e-10
            beats = better and risk and w * 16 >= 9 * n
            values = (
                eq,
                tr if ne >= 40 else -1.0,
                min(np.cbrt(tr), screen / tr) if ne >= 40 and n25 >= 10 else -1.0e9,
                eq if risk else -1.0,
                eq if beats else -1.0,
            )
            for t in range(boundaries[j], boundaries[j + 1]):
                c = kind[t]
                m = multiplicity[t]
                counts[i, c, 0] += m * int(beats)
                counts[i, c, 1] += m * int(ne >= 40)
                counts[i, c, 2] += m * int(better)
                counts[i, c, 3] += m
                for h in range(5):
                    old = maxima[i, c, h]
                    if values[h] > old or (
                        values[h] == old and sindex[t] < arg[i, c, h]
                    ):
                        maxima[i, c, h] = values[h]
                        arg[i, c, h] = sindex[t]
    return maxima, arg, counts


@njit(cache=True)
def merge(left, right, binv, group, values, arg, counts, best, bb, ss, total):
    for i in range(len(binv)):
        row = binv[i]
        if row < left or row >= right:
            continue
        row -= left
        g = group[i]
        for s in range(48):
            for j in range(4):
                total[g, s, j] += counts[row, s, j]
            for k in range(5):
                value = values[row, s, k]
                if value > best[g, s, k] or (
                    value == best[g, s, k] and i < bb[g, s, k]
                ):
                    best[g, s, k] = value
                    bb[g, s, k] = i
                    ss[g, s, k] = arg[row, s, k]


def checkpoint(file, signature, finish, results):
    tmp = file.with_suffix(".tmp.npz")
    np.savez_compressed(
        tmp,
        signature=signature,
        finish=finish,
        score=results[0],
        buy=results[1],
        sell=results[2],
        count=results[3],
    )
    tmp.replace(file)


def direct(x, b, s, parts, comp, bmap, smap, bi, si, folder=None):
    h, o = ext.trace(x, b[bi], s[si], parts)
    values = kernel.metrics(comp[0][bmap[bi]], *comp[1:4], smap[si], *comp[4:])
    audit.verify_summary(values, h, o)
    if folder:
        replay.persist(folder, "nav", h)
        replay.persist(folder, "trades", o)
        replay.persist(folder, "periods", audit.slices(h, o).reset_index())
    return values


def setup(x, blocks, b, s, spec, parts, folder):
    tic = perf_counter()
    a = x.a
    nxt, bid, binv = ext.entry_sets(x, blocks)
    eids = np.unique(nxt)[1:]
    require(len(eids) > 0 and len(eids) < 32767, "无可用事件或溢出")
    print(
        x.mode,
        "unique entries",
        len(bid),
        len(eids),
        "events",
        round(perf_counter() - tic, 1),
        flush=True,
    )
    ext_dates, sid, sinv = ext.exits(x, spec, eids, parts)
    dates = np.ascontiguousarray(ext_dates.T)
    del ext_dates
    print(
        x.mode,
        "unique exit paths",
        len(sid),
        len(bid) * len(sid),
        round(perf_counter() - tic, 1),
        flush=True,
    )
    original_b, original_s = design.grid("strategy")
    control = kernel.end_dates(original_s, eids, events.exit_args(x))
    require(
        np.array_equal(control, dates[:, sinv[: len(original_s)]].T),
        "原始 3250 组退出日不符",
    )
    del control
    # 新买点使可达事件变多，原卖方等价类可能更细。买方坐标必须保持完全相等。
    path = search.GRID / f"strategy_base_{x.mode}" / "maps.npz"
    with np.load(path) as src:
        require(
            np.array_equal(bid[binv[: len(original_b)]], src["buys"]),
            "原始 112616 组入场路径不符",
        )
    remap = np.full(3 * len(x.df) + 1, -1, np.int16)
    remap[eids] = np.arange(len(eids), dtype=np.int16)
    compact = remap[nxt]
    del nxt
    ids, curves = kernel.table(
        dates, eids, x.signals, a.p.mark, a.p.aopen, SIDE, a.stop, a.cuts, a.begin
    )
    comp = (compact, dates, ids, curves, a.begin, a.stop, a.cuts)
    aliases = sell_aliases(sinv, spec[:, 0])
    np.savez_compressed(folder / "maps.npz", buys=bid[binv], sells=sid[sinv])
    gen = np.random.default_rng(20261215)
    pos = 0
    for block in blocks:
        bi = pos + int(gen.integers(len(block)))
        si = int(gen.integers(len(s)))
        direct(x, b, spec, parts, comp, binv, sinv, bi, si)
        pos += len(block)
    for r in pd.read_csv(path.with_name("winners.csv")).itertuples():
        out = direct(x, b, spec, parts, comp, binv, sinv, r.buy_id, r.sell_id)
        require(
            np.allclose(
                out, [getattr(r, k) for k in kernel.FIELDS], atol=1.0e-9, rtol=0
            ),
            "原网格最优未复现",
        )
    print(
        x.mode, "all original paths checked", round(perf_counter() - tic, 1), flush=True
    )
    return comp, aliases, binv, sinv


def verified(
    folder, results, keys, expected, x, b, s, spec, parts, comp, binv, sinv, baseline
):
    maxima, bmap, smap, tally = results
    require(
        np.array_equal(tally[:, :, 3], expected) and expected.sum() == len(b) * len(s),
        "扩展网格未闭合",
    )
    summaries = []
    picks = []
    for k, tag in enumerate(search.NAMES):
        vals = maxima[:, :, k].reshape(-1)
        q = pd.DataFrame(
            dict(
                legacy=np.repeat(keys[:, 0], 48),
                pool=np.repeat(keys[:, 1], 48),
                gate=np.repeat(keys[:, 2], 48),
                sell=np.tile(np.arange(48), len(keys)),
                buy_id=bmap[:, :, k].ravel(),
                sell_id=smap[:, :, k].ravel(),
                score=vals,
                choice=tag,
            )
        )
        for i, key in enumerate((*summarize.COUNTS, "total")):
            q[key] = tally[:, :, i].ravel()
        q = q[q.buy_id >= 0].copy()
        if q.empty:
            continue
        if k == 2:
            q["score"] = np.log(q["score"])
        top = q.sort_values(
            ["score", "buy_id", "sell_id"], ascending=[False, True, True]
        ).iloc[0]
        bi, si = int(top.buy_id), int(top.sell_id)
        values = direct(x, b, spec, parts, comp, binv, sinv, bi, si, folder / tag)
        score = list(search.scores(np.array([values]), baseline))[k][0]
        require(abs(score - top.score) < 1.0e-9, "扩展网格最优分值不符")
        summaries.append(
            dict(
                mode=x.mode,
                choice=tag,
                score=score,
                buy_id=bi,
                sell_id=si,
                **dict(zip(kernel.FIELDS, values, strict=True)),
                **dict(zip(ext.BUY_FIELDS, b[bi], strict=True)),
                **dict(zip(ext.SELL_FIELDS, s[si], strict=True)),
            )
        )
        picks.append(q)
    fam = pd.concat(picks, ignore_index=True)
    # 再复核全部分策略极值。取唯一坐标，防止等价路径掩盖计数错误。
    pairs = fam[["buy_id", "sell_id"]].drop_duplicates().reset_index(drop=True)
    checked = lookup(
        comp, binv[pairs.buy_id.to_numpy()], sinv[pairs.sell_id.to_numpy()]
    )
    for i, key in enumerate(kernel.FIELDS):
        pairs[key] = checked[:, i]
    fam = fam.merge(pairs, on=["buy_id", "sell_id"], validate="many_to_one")
    for tag, scores in zip(
        search.NAMES,
        search.scores(fam[list(kernel.FIELDS)].to_numpy(), baseline),
        strict=True,
    ):
        ok = fam.choice == tag
        require(
            np.allclose(fam.loc[ok, "score"], scores[ok], atol=1.0e-10, rtol=0),
            "策略族最优分值不符",
        )
    fam.to_parquet(folder / "families.parquet", index=False)
    winners = pd.DataFrame(summaries)
    replay.persist(folder, "winners", winners)
    print(
        winners[["mode", "choice", "equity", "train", "screen", "n", "w", "dd"]]
        .round(6)
        .to_string(index=False),
        flush=True,
    )
    return len(pairs)


@njit(cache=True, parallel=True)
def lookup(comp, buy, sell):
    data = np.empty((len(buy), 10))
    for i in prange(len(buy)):
        values = kernel.metrics(
            comp[0][buy[i]],
            comp[1],
            comp[2],
            comp[3],
            sell[i],
            comp[4],
            comp[5],
            comp[6],
        )
        for j in range(10):
            data[i, j] = values[j]
    return data


def one(a, mode, coords, baseline, test):
    blocks, b, s, spec, keys, eg = coords
    folder = ext.ROOT / mode
    folder.mkdir(exist_ok=True, parents=True)
    x = events.tape(a, mode, stock=False)
    started = perf_counter()
    signature = sha256(fc.grid_hash(x, b, s).encode())
    signature.update(Path(ext.__file__).read_bytes())
    signature.update(Path(__file__).read_bytes())
    parts = ext.masks(x)
    for array in parts:
        signature.update(array.tobytes())
    comp, aliases, binv, sinv = setup(x, blocks, b, s, spec, parts, folder)
    for z in [*comp[:4], binv, sinv]:
        signature.update(memoryview(z).cast("B"))
    sig = signature.hexdigest()
    tally = np.zeros((len(keys), 48, 4), np.int64)
    scores = np.broadcast_to(ds.SENTINELS, (len(keys), 48, 5)).copy()
    bb = np.full(scores.shape, -1, np.int32)
    results = (scores, bb, bb.copy(), tally)
    offset = 0
    resume = folder / "scan.npz"
    if resume.exists() and not test:
        with np.load(resume) as d:
            require(d["signature"].item() == sig, "扩展网格断点不匹配")
            offset = int(d["finish"])
            results = tuple(d[k] for k in ("score", "buy", "sell", "count"))
    end = len(comp[0]) if not test else min(len(comp[0]), test)
    for i in range(offset, end, SIZE):
        j = min(i + SIZE, end)
        result = cell(comp[0][i:j], *comp[1:], *aliases, baseline.equity, baseline.dd)
        merge(i, j, binv, eg, *result, *results)
        if not test and (j == end or j % (SIZE * 4) == 0):
            checkpoint(resume, sig, j, results)
        print(
            mode,
            j,
            end,
            round(float(results[0].max()), 4),
            round(perf_counter() - started, 1),
            flush=True,
        )
    if test:
        require(
            results[-1][:, :, 3].sum() == (binv < end).sum() * len(s),
            "抽样名义数量不符",
        )
        return
    expected = np.bincount(eg)[:, None].astype(np.int64) * np.bincount(spec[:, 0])
    checked = verified(
        folder,
        results,
        keys,
        expected,
        x,
        b,
        s,
        spec,
        parts,
        comp,
        binv,
        sinv,
        baseline,
    )
    totals = dict(
        mode=mode,
        buy_count=len(b),
        sell_count=len(s),
        total=len(b) * len(s),
        paths=len(comp[0]),
        exit_paths=comp[1].shape[1],
        evaluated=len(comp[0]) * comp[1].shape[1],
        checked=checked,
        counts=results[-1].sum(axis=(0, 1)).tolist(),
        version=sig,
        seconds=perf_counter() - started,
    )
    (folder / "done.json").write_text(json.dumps(totals, indent=2), encoding="utf8")


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--modes", nargs="+", choices=CORE, default=CORE)
    cli.add_argument("--test", type=int, default=0)
    opt = cli.parse_args()
    check()
    ext.ROOT.mkdir(exist_ok=True, parents=True)
    coords = coordinates()
    blocks, b, s, spec, keys, eg = coords
    pd.DataFrame(b, columns=ext.BUY_FIELDS).to_parquet(
        ext.ROOT / "buy.parquet", index=False
    )
    pd.DataFrame(s, columns=ext.SELL_FIELDS).to_parquet(
        ext.ROOT / "sell.parquet", index=False
    )
    print(len(b), len(s), len(b) * len(s), flush=True)
    baseline = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"]
    a = events.assets()
    events.with_book(a, "base")
    for mode in opt.modes:
        one(a, mode, coords, baseline, opt.test)
        gc.collect()
    if not opt.test:
        replay.persist(
            ext.ROOT,
            "winners",
            pd.concat([pd.read_csv(ext.ROOT / m / "winners.csv") for m in opt.modes]),
        )


if __name__ == "__main__":
    main()
