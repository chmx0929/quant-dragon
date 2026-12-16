"""旧六项常规日线退出及其参数，与原买点及内部阈值扩展整组交叉。"""

import argparse
from time import perf_counter

import numpy as np
import pandas as pd

from . import audit, by_strategy, events, historical_exits as ex, integrated, interior
from . import internal_search as ext, kernel, replay, search, summarize
from .settings import OUT, SIDE, check, require

MODES = ("joint_fin", "online", "joint", integrated.MODE)


def coordinates():
    blocks = list(interior.buy_blocks())
    b = np.concatenate(blocks)
    families, specs = zip(*ex.parameters(), strict=True)
    bkeys, binv = np.unique(
        b[:, [6, 0, 1]].astype(np.int32), axis=0, return_inverse=True
    )
    require(len(set(specs)) == len(specs) and ex.BASE in specs, "历史卖点重复或缺失")
    return (
        blocks,
        b,
        np.array(specs, np.int32),
        bkeys,
        binv.ravel().astype(np.int32),
        np.array(families, np.int32),
    )


def verify(x, b, s, stocks, groups, comp, binv, sinv, bi, si, folder=None):
    xx, buy = interior.direct_args(x, b[bi])
    h, o = ex.trace(xx, buy, s[si], stocks, groups)
    values = kernel.metrics(comp[0][binv[bi]], *comp[1:4], sinv[si], *comp[4:])
    audit.verify_summary(values, h, o)
    if folder:
        replay.persist(folder, "nav", h)
        replay.persist(
            folder,
            "trades",
            integrated.annotate(x, o) if x.mode == integrated.MODE else o,
        )
        replay.persist(folder, "periods", audit.slices(h, o).reset_index())
    return values


def readback(x, b, s, stocks, groups, comp, binv, sinv, keys, base, state, folder):
    best, bids, sids, tally = state
    tables = []
    for k, tag in enumerate(search.NAMES):
        i, j = np.nonzero(bids[:, :, k] >= 0)
        if not len(i):
            continue
        d = pd.DataFrame(
            dict(
                mode=x.mode,
                choice=tag,
                legacy=keys[i, 0],
                pool=keys[i, 1],
                gate=keys[i, 2],
                family=j,
                buy_id=bids[i, j, k],
                sell_id=sids[i, j, k],
                score=best[i, j, k],
            )
        )
        if k == 2:
            d["score"] = np.log(d.score)
        for z, name in enumerate((*summarize.COUNTS, "total")):
            d[name] = tally[i, j, z]
        tables.append(d)
    q = pd.concat(tables, ignore_index=True)
    coords = q[["buy_id", "sell_id"]].drop_duplicates().reset_index(drop=True)
    checked = ext.lookup(
        comp, binv[coords.buy_id.to_numpy()], sinv[coords.sell_id.to_numpy()]
    )
    for i, name in enumerate(kernel.FIELDS):
        coords[name] = checked[:, i]
    q = q.merge(coords, on=["buy_id", "sell_id"], validate="many_to_one")
    for tag, score in zip(
        search.NAMES,
        search.scores(q[list(kernel.FIELDS)].to_numpy(), base),
        strict=True,
    ):
        ix = q.choice == tag
        require(
            np.allclose(q.loc[ix, "score"], score[ix], atol=1.0e-9, rtol=0),
            "旧卖点成绩偏差",
        )
    q.to_parquet(folder / "families.parquet", index=False)
    rows = []
    for row in search.winners(q).itertuples():
        v = verify(
            x,
            b,
            s,
            stocks,
            groups,
            comp,
            binv,
            sinv,
            row.buy_id,
            row.sell_id,
            folder / row.choice,
        )
        rows.append(
            dict(
                mode=x.mode,
                choice=row.choice,
                buy_id=row.buy_id,
                sell_id=row.sell_id,
                family=ex.GROUPS[row.family],
                **dict(zip(interior.BUY_FIELDS, b[row.buy_id], strict=True)),
                **dict(zip(ex.FIELDS, s[row.sell_id], strict=True)),
                **dict(zip(kernel.FIELDS, v, strict=True)),
            )
        )
    frame = pd.DataFrame(rows)
    replay.persist(folder, "winners", frame)
    print(
        frame[["mode", "choice", "family", "equity", "dd", "n", "w", "train", "screen"]]
        .round(6)
        .to_string(index=False),
        flush=True,
    )
    return len(coords)


def one(x, coords, stocks, groups, base, test):
    begin = perf_counter()
    blocks, b, s, keys, bgroup, sgroup = coords
    a = x.a
    folder = ex.ROOT / x.mode
    folder.mkdir(exist_ok=True, parents=True)
    paths, bid, binv = interior.entry_sets(x, blocks)
    eids = np.unique(paths)[1:]
    require(len(eids) > 0, "未触达成交事件")
    raw = ex.exits(
        s, eids, x.signals, x.df.k.to_numpy(np.int32), stocks, groups, a.stop
    )
    reduced, sid, sinv = kernel.unique_rows([raw])
    dates = np.ascontiguousarray(reduced.T)
    del raw, reduced
    ids, curves = kernel.table(
        dates, eids, x.signals, a.p.mark, a.p.aopen, SIDE, a.stop, a.cuts, a.begin
    )
    remap = np.full(3 * len(x.df) + 1, -1, np.int32)
    remap[eids] = np.arange(len(eids), dtype=np.int32)
    comp = (remap[paths], dates, ids, curves, a.begin, a.stop, a.cuts)
    del paths
    print(
        x.mode,
        "paths",
        len(bid),
        len(sid),
        len(bid) * len(sid),
        "events",
        len(eids),
        round(perf_counter() - begin, 1),
        flush=True,
    )
    default = next(i for i, spec in enumerate(s) if tuple(spec) == ex.BASE)
    regular = verify(
        x,
        b,
        s,
        stocks,
        groups,
        comp,
        binv,
        sinv,
        96532,
        default,
        folder / "reference" if not test else None,
    )
    gen = np.random.default_rng(20261215)
    for k in np.unique(sgroup):
        bi = gen.integers(len(b))
        si = gen.choice(np.flatnonzero(sgroup == k))
        verify(x, b, s, stocks, groups, comp, binv, sinv, bi, si)
    print("checked regular", regular[:6], flush=True)
    aliases = ext.sell_aliases(sinv, sgroup)
    totals = np.zeros((len(keys), 48, 4), np.int64)
    best = np.broadcast_to(by_strategy.SENTINELS, (len(keys), 48, 5)).copy()
    bb = np.full(best.shape, -1, np.int32)
    state = best, bb, bb.copy(), totals
    stop = len(bid) if not test else min(len(bid), test)
    for start in range(0, stop, 2000):
        end = min(start + 2000, stop)
        cell = ext.cell(comp[0][start:end], *comp[1:], *aliases, base.equity, base.dd)
        ext.merge(start, end, binv, bgroup, *cell, *state)
        if end % 10000 == 0 or end == stop:
            print(
                x.mode,
                end,
                stop,
                round(float(best.max()), 5),
                round(perf_counter() - begin, 1),
                flush=True,
            )
    require(totals[:, :, 3].sum() == (binv < stop).sum() * len(s), "旧卖点计数不闭合")
    if test:
        return
    expected = np.bincount(bgroup)[:, None].astype(np.int64) * np.bincount(
        sgroup, minlength=48
    )
    require(np.array_equal(totals[:, :, 3], expected), "旧卖点策略坐标未全部覆盖")
    checked = readback(
        x, b, s, stocks, groups, comp, binv, sinv, keys, base, state, folder
    )
    np.savez_compressed(folder / "maps.npz", buys=bid[binv], sells=sid[sinv])
    info = dict(
        mode=x.mode,
        buy_coords=len(b),
        sell_coords=len(s),
        total=len(b) * len(s),
        unique=len(bid) * len(sid),
        checked=checked,
        old_equity=regular[0],
        old_dd=regular[1],
        old_n=regular[4],
        **dict(zip(summarize.COUNTS, totals.sum(axis=(0, 1))[:3], strict=True)),
        seconds=perf_counter() - begin,
    )
    replay.persist(folder, "summary", pd.DataFrame([info]))


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--modes", nargs="+", choices=MODES, default=MODES)
    cli.add_argument("--test", type=int, default=0)
    args = cli.parse_args()
    check()
    ex.ROOT.mkdir(exist_ok=True, parents=True)
    coords = coordinates()
    blocks, b, s, keys, bgroup, sgroup = coords
    print(len(b), len(s), len(b) * len(s), flush=True)
    if not args.test:
        pd.DataFrame(b, columns=interior.BUY_FIELDS).to_parquet(
            ex.ROOT / "buy.parquet", index=False
        )
        meta = pd.DataFrame(s, columns=ex.FIELDS)
        meta["family"] = [ex.GROUPS[i] for i in sgroup]
        meta["enabled"] = [
            "、".join(name for i, name in enumerate(ex.LABELS) if mask & (1 << i))
            for mask in s[:, 0]
        ]
        replay.persist(ex.ROOT, "sell", meta.rename_axis("sell_id").reset_index())
    a = events.assets()
    events.with_book(a, "base")
    stocks = ex.stock(a)
    charts = [ex.classification(*z) for z in ex.chart(a.p, a.df)]
    base = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"]
    for mode in args.modes:
        x = events.tape(a, mode, stock=False)
        one(x, coords, stocks, charts[int(mode != "online")], base, args.test)
    if not args.test:
        for name in ("summary", "winners"):
            replay.persist(
                ex.ROOT,
                name,
                pd.concat(
                    [
                        pd.read_csv(ex.ROOT / m / (name + ".csv"))
                        for m in MODES
                        if (ex.ROOT / m / (name + ".csv")).exists()
                    ],
                    ignore_index=True,
                ),
            )


if __name__ == "__main__":
    main()
