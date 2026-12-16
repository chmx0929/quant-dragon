"""形态与全部附加买点、排序、高开线、卖点参数交叉。按形态、候选池、买点、卖点做无损极值统计。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit

from . import audit, by_strategy, design, events, full_cross, internal_search as ext
from . import (
    kernel,
    replay,
    search,
    summarize,
    technical_forms as forms,
    technical_universe as universe,
)
from .settings import OUT, SIDE, check, require

MODES = ("joint_fin", "online")
ROOT = universe.DIR
BLOCK = 48


def setup(x, masks, sells):
    # 只压缩当前形态可触达的入场事件。强制保留三种延迟，迟到信号禁止越过样本末日。
    a = x.a
    include = np.unpackbits(
        np.bitwise_or.reduce(masks, axis=0), count=len(x.df)
    ).astype(bool)
    ok = (x.buy_args[6] < 950) & ((x.signals[:, 0, None] + 1 + np.arange(3)) < a.stop)
    eids = np.flatnonzero((include[:, None] & ok).ravel()).astype(np.int32)
    remap = np.full(ok.size + 1, -1, np.int32)
    remap[eids] = np.arange(len(eids), dtype=np.int32)
    if not len(eids):
        dates = np.empty((0, 1), np.int16)
        ids = np.empty((0, 1), np.int32)
        curves = np.empty((0, 6), float)
        sinv = np.zeros(len(sells), np.int32)
    else:
        raw = kernel.end_dates(sells, eids, events.exit_args(x))
        require(raw.min() >= 0 and raw.max() <= a.stop, "形态退出越界")
        dates, _, sinv = kernel.unique_rows([raw])
        del raw
        dates = np.ascontiguousarray(dates.T)
        ids, curves = kernel.table(
            dates, eids, x.signals, a.p.mark, a.p.aopen, SIDE, a.stop, a.cuts, a.begin
        )
    return (
        remap,
        (dates, ids, curves, a.begin, a.stop, a.cuts),
        ext.sell_aliases(sinv, sells[:, 0]),
        sinv,
    )


@njit(cache=True)
def accumulate(
    left, right, binv, groups, first, weight, values, arg, counts, best, bb, ss, total
):
    """合并入选集完全相同的门槛。路径等价时按最小原始编号打破平手。"""
    width = len(groups)
    for index in range(len(binv)):
        row = binv[index]
        if not left <= row < right:
            continue
        row -= left
        form = index // width
        b = index % width
        i = first[form] * width + b
        g = groups[b]
        for s in range(48):
            for j in range(4):
                total[g, s, j] += weight[form] * counts[row, s, j]
            for k in range(5):
                value = values[row, s, k]
                if value > best[g, s, k] or (
                    value == best[g, s, k] and i < bb[g, s, k]
                ):
                    best[g, s, k] = value
                    bb[g, s, k] = i
                    ss[g, s, k] = arg[row, s, k]


def masks_for(engine, specs, key):
    rows = {}
    first = []
    counts = []
    ids = []
    for i, spec in enumerate(specs):
        if spec["form"] != key:
            continue
        packed = np.packbits(engine.mask(**spec)).tobytes()
        row = rows.setdefault(packed, len(rows))
        if row == len(first):
            first.append(i)
            counts.append(0)
        counts[row] += 1
        ids.append(row)
    masks = np.frombuffer(b"".join(rows), np.uint8).reshape(len(rows), -1)
    return (
        masks,
        np.asarray(first, np.int32),
        np.asarray(counts, np.int32),
        np.asarray(ids, np.int32),
    )


def generate(engine, masks, buys):
    for packed in masks:
        keep = np.unpackbits(packed, count=len(engine.x.df)).astype(bool)
        yield events.paths(buys, engine.args(keep), engine.x.a.begin)


def validate(engine, specs, b, s, bids, sids):
    fids, indices = np.divmod(bids, len(b))
    results = np.empty((len(indices), len(kernel.FIELDS)), float)
    for f in np.unique(fids):
        pos = np.flatnonzero(fids == f)
        x = engine.adjusted(specs[f])
        results[pos] = summarize.evaluate(x, b[indices[pos]], s[sids[pos]])[0]
    return results


def direct(engine, spec, buy, sell, folder=None):
    x = engine.adjusted(spec)
    h, o = audit.trace(x, buy, sell)
    values, history = summarize.evaluate(x, buy[None, :], sell[None, :], daily=True)
    audit.verify_summary(values[0], h, o)
    require(np.allclose(history[0], h.nav, atol=1.0e-9, rtol=0), "形态复核逐日不符")
    if folder:
        replay.persist(folder, "nav", h)
        replay.persist(folder, "trades", o)
        replay.persist(folder, "periods", audit.slices(h, o).reset_index())
        replay.persist(
            folder,
            "parameters",
            pd.DataFrame(
                [
                    dict(
                        mode=x.mode,
                        **spec,
                        pool=int(buy[0]),
                        gate=int(buy[1]),
                        rank=int(buy[2]),
                        gap=buy[5],
                        **dict(zip(design.SELL_COLS, sell, strict=True)),
                        **dict(zip(kernel.FIELDS, values[0], strict=True)),
                    )
                ]
            ),
        )
    return values[0]


def materialize(folder, engine, specs, b, s, base, groups, key, state):
    extrema, bb, ss, tally = state
    tables = []
    for k, choice in enumerate(search.NAMES):
        g, j = np.nonzero(bb[:, :, k] >= 0)
        if not len(g):
            continue
        frame = pd.DataFrame(
            dict(
                mode=engine.x.mode,
                form=key,
                pool=groups[g, 0],
                gate=groups[g, 1],
                sell=j,
                choice=choice,
                score=extrema[g, j, k],
                buy_id=bb[g, j, k],
                sell_id=ss[g, j, k],
            )
        )
        if k == 2:
            frame["score"] = np.log(frame.score)
        for col, name in enumerate((*summarize.COUNTS, "total")):
            frame[name] = tally[g, j, col]
        tables.append(frame)
    fam = pd.concat(tables, ignore_index=True)
    coords = fam[["buy_id", "sell_id"]].drop_duplicates().reset_index(drop=True)
    checks = validate(
        engine, specs, b, s, coords.buy_id.to_numpy(), coords.sell_id.to_numpy()
    )
    for idx, name in enumerate(kernel.FIELDS):
        coords[name] = checks[:, idx]
    fam = fam.merge(coords, on=["buy_id", "sell_id"], validate="many_to_one")
    for tag, scores in zip(
        search.NAMES,
        search.scores(fam[list(kernel.FIELDS)].to_numpy(), base),
        strict=True,
    ):
        match = fam.choice == tag
        require(
            np.allclose(fam.loc[match, "score"], scores[match], atol=1e-9, rtol=0),
            "形态分组最优与账户偏离",
        )
    fids, indices = np.divmod(fam.buy_id.to_numpy(), len(b))
    fam["form_id"] = fids
    fam["entry_id"] = indices
    require(
        all(specs[i]["form"] == key for i in np.unique(fids))
        and np.array_equal(b[indices, :2], fam[["pool", "gate"]])
        and np.array_equal(s[fam.sell_id.to_numpy(), 0], fam.sell.to_numpy()),
        "形态坐标不属于原组",
    )
    fam["rank"] = b[indices, 2].astype(int)
    fam["gap"] = b[indices, 5]
    for i, name in enumerate(design.SELL_COLS[1:], 1):
        fam[name] = s[fam.sell_id.to_numpy(), i]
    fam.to_parquet(folder / "families.parquet", index=False)
    tops = search.winners(fam)
    for row in tops.itertuples():
        v = direct(
            engine,
            specs[row.form_id],
            b[row.entry_id],
            s[row.sell_id],
            folder / row.choice,
        )
        require(
            np.allclose(v, [getattr(row, k) for k in kernel.FIELDS], atol=1e-9, rtol=0),
            "形态极值逐笔偏离",
        )
    replay.persist(folder, "winners", tops)
    return len(coords)


def run_form(engine, specs, key, b, s, base, signature, test):
    x = engine.x
    tic = perf_counter()
    folder = ROOT / x.mode / key
    folder.mkdir(exist_ok=True, parents=True)
    masks, first, weights, ids = masks_for(engine, specs, key)
    sig = signature.copy()
    for z in (masks, first, weights, ids):
        sig.update(z.tobytes())
    version = sig.hexdigest()
    done = folder / "done.json"
    if done.exists() and not test:
        meta = json.loads(done.read_text(encoding="utf8"))
        require(meta["version"] == version, "形态来源有变化 " + key)
        return meta
    remap, comp, aliases, sinv = setup(x, masks, s)
    print(
        x.mode,
        key,
        "shapes",
        len(ids),
        "distinct",
        len(first),
        "events",
        len(comp[0]),
        "exit paths",
        comp[0].shape[1],
        flush=True,
    )
    groups, group = np.unique(b[:, :2].astype(np.int32), axis=0, return_inverse=True)
    group = group.astype(np.int32).ravel()
    total = np.zeros((len(groups), 48, 4), np.int64)
    best = np.broadcast_to(by_strategy.SENTINELS, (len(groups), 48, 5)).copy()
    bb = np.full(best.shape, -1, np.int32)
    state = (best, bb, bb.copy(), total)
    offset = unique = 0
    file = folder / "progress.npz"
    if file.exists() and not test:
        with np.load(file) as data:
            require(str(data["version"]) == version, "形态断点有变化 " + key)
            offset, unique = int(data["offset"]), int(data["unique"])
            state = tuple(data[k] for k in ("score", "buy", "sell", "count"))
    stop = len(first) if not test else min(test, len(first))
    for start in range(offset, stop, BLOCK):
        end = min(start + BLOCK, stop)
        raw, _, inv = kernel.unique_rows(generate(engine, masks[start:end], b))
        require((remap[raw[raw >= 0]] >= 0).all(), "遗漏可能成交")
        paths = remap[raw]
        del raw
        unique += len(paths)
        for i in range(0, len(paths), 2000):
            right = min(i + 2000, len(paths))
            results = ext.cell(paths[i:right], *comp, *aliases, base.equity, base.dd)
            accumulate(
                i,
                right,
                inv,
                group,
                first[start:end],
                weights[start:end],
                *results,
                *state,
            )
        # 每个分块在单独选定的原坐标上进行一次逐日核对。
        j = (end * 1321) % len(b)
        si = (end * 2371) % len(s)
        actual = direct(engine, specs[first[end - 1]], b[j], s[si])
        expected = kernel.metrics(
            paths[inv[-len(b) + j]], *comp[:3], sinv[si], *comp[3:]
        )
        require(np.allclose(actual, expected, atol=1e-9, rtol=0), "分块日线抽查不符")
        del paths
        require(
            state[-1][:, :, 3].sum() == weights[:end].sum() * len(b) * len(s),
            "分块坐标遗漏",
        )
        if not test:
            tmp = folder / "progress.tmp.npz"
            np.savez_compressed(
                tmp,
                version=version,
                offset=end,
                unique=unique,
                score=state[0],
                buy=state[1],
                sell=state[2],
                count=state[3],
            )
            tmp.replace(file)
        print(
            x.mode,
            key,
            end,
            "/",
            stop,
            "paths",
            unique,
            "peak",
            round(float(state[0].max()), 5),
            round(perf_counter() - tic, 1),
            flush=True,
        )
    if test:
        return
    expect = (
        np.bincount(group)[:, None].astype(np.int64) * len(ids) * np.bincount(s[:, 0])
    )
    require(
        np.array_equal(state[-1][:, :, 3], expect)
        and expect.sum() == len(ids) * len(b) * len(s),
        "形态网格未闭合",
    )
    checked = materialize(folder, engine, specs, b, s, base, groups, key, state)
    totals = dict(
        mode=x.mode,
        form=key,
        forms=len(ids),
        distinct=len(first),
        paths=unique,
        exit_paths=comp[0].shape[1],
        total=len(ids) * len(b) * len(s),
        evaluated=unique * comp[0].shape[1],
        checked=checked,
        version=version,
        seconds=perf_counter() - tic,
    )
    totals.update(
        dict(
            zip(summarize.COUNTS, state[-1].sum(axis=(0, 1))[:3].tolist(), strict=True)
        )
    )
    np.savez_compressed(
        folder / "mapping.npz",
        form=ids,
        representative=first,
        weight=weights,
        sell=sinv,
    )
    done.write_text(json.dumps(totals, indent=2), encoding="utf8")
    return totals


def collect(modes, keys):
    meta = []
    tables = []
    for mode in modes:
        for key in keys:
            root = ROOT / mode / key
            meta.append(json.loads((root / "done.json").read_text(encoding="utf8")))
            tables.append(pd.read_csv(root / "winners.csv"))
    winners = pd.concat(tables, ignore_index=True)
    detail = winners.merge(
        pd.DataFrame(list(forms.terms())).rename_axis("form_id").reset_index(),
        on=["form_id", "form"],
        suffixes=("", "_threshold"),
        validate="many_to_one",
    )
    replay.persist(ROOT, "totals", pd.DataFrame(meta))
    replay.persist(ROOT, "winners", detail)
    best = detail.sort_values(
        ["score", "buy_id", "sell_id"], ascending=[False, True, True]
    ).drop_duplicates(["mode", "choice"])
    replay.persist(ROOT, "best", best)
    print(
        best[
            [
                "mode",
                "choice",
                "form",
                "form_id",
                "entry_id",
                "sell_id",
                "equity",
                "train",
                "screen",
                "n",
                "dd",
            ]
        ].to_string(index=False),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--modes", nargs="+", choices=MODES, default=MODES)
    cli.add_argument(
        "--forms", nargs="+", choices=tuple(forms.LABELS), default=tuple(forms.LABELS)
    )
    cli.add_argument("--test", type=int, default=0)
    cli.add_argument("--collect", action="store_true")
    opt = cli.parse_args()
    check()
    if opt.collect:
        collect(opt.modes, opt.forms)
        return
    a = universe.assets()
    b = forms.buys()
    s = np.asarray(list(design.sells()), np.int32)
    specs = list(forms.terms())
    base = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"]
    if not opt.test:
        replay.persist(
            ROOT, "forms", pd.DataFrame(specs).rename_axis("form_id").reset_index()
        )
        replay.persist(
            ROOT,
            "entries",
            pd.DataFrame(b[:, [0, 1, 2, 5]], columns=["pool", "gate", "rank", "gap"])
            .rename_axis("entry_id")
            .reset_index(),
        )
    for mode in opt.modes:
        x = universe.tape(a, mode)
        engine = forms.Forms(x)
        forms.verify(engine)
        sig = sha256(full_cross.grid_hash(x, b, s).encode())
        for path in (__file__, forms.__file__, universe.__file__, ext.__file__):
            sig.update(Path(path).read_bytes())
        for z in (a.p.aopen, a.p.mark, a.p.adj, a.protect, a.sell, a.cuts):
            sig.update(z.tobytes())
        for key in opt.forms:
            run_form(engine, specs, key, b, s, base, sig, opt.test)
        del x, engine
    if (
        not opt.test
        and set(opt.modes) == set(MODES)
        and set(opt.forms) == set(forms.LABELS)
    ):
        collect(opt.modes, opt.forms)


if __name__ == "__main__":
    main()
