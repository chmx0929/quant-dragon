"""完整保留每个买点每日候选。带附加公告风险时重排，早上新增风险只撤单。"""

from contextlib import contextmanager
import argparse
import gc
import json
from time import perf_counter
from unittest.mock import patch
import numpy as np
import pandas as pd
from numba import njit
from . import bank, blend_grid as bg, enriched, lagged, links, panel, recipes, roster
from .common import init, table, dump, digest
from ..settings import require


@njit(cache=True)
def members(day, stock, flags, styles, guard, theme, rank, axis, market, begin):
    sources = []
    scores = []
    for t in range(len(day)):
        i = day[t] - begin
        for k in range(len(axis)):
            if not market[axis[k, 5], i]:
                continue
            if not flags[t, axis[k, 0]]:
                continue
            if (
                not styles[t, axis[k, 1]]
                or not guard[t, axis[k, 2]]
                or not theme[t, axis[k, 3]]
            ):
                continue
            scores.append(rank[t, axis[k, 4]])
            sources.append(
                (np.int32(k), np.int32(t), np.int32(day[t]), np.int32(stock[t]))
            )
    out = np.empty((len(scores), 4), np.int32)
    for i, z in enumerate(sources):
        out[i, 0], out[i, 1], out[i, 2], out[i, 3] = z
    return out, np.asarray(scores, np.float32)


def route(b, frame, mask=None):
    eligible = frame
    if mask is not None:
        t, j = frame.t.to_numpy(), frame.j.to_numpy()
        eligible = frame.loc[~mask[t, j]]
    rows = eligible.drop_duplicates(["expert", "t"], keep="first")
    picks = np.full(b.size, -1, np.int16)
    picks[rows.expert, rows.t - b.a.begin] = rows.j
    return picks


def candidate_root():
    return roster.directory() / "catalog"


def single(b):
    out = candidate_root()
    a = b.a
    tic = perf_counter()
    book = b.book
    modes = ["priority", "agree", "backed", "clear"]
    extra = []
    for cfg in book.itertuples():
        entry = cfg.entry
        cols = []
        for choices in (recipes.SORT, recipes.THEMES, recipes.QUALITY):
            cols.append(entry % len(choices))
            entry //= len(choices)
        extra.append([modes.index(cfg.mode), entry, *reversed(cols), cfg.market])
    perms = np.asarray(extra, np.int32)
    market = b.tags.gates
    parts = []
    with lagged.alternate(a):
        for f, last in links.blocks(a.p):
            raw = panel.block(a, f)
            x = panel.aligned(a, raw, "priority")
            accept = np.column_stack(
                [panel.basic(raw.loc[x.index], mode) for mode in modes]
            )
            h, w = recipes.filters(x)
            ids, values = members(
                x.t.to_numpy(),
                x.j.to_numpy(),
                accept,
                recipes.shapes(x),
                h,
                w,
                recipes.ranks(x),
                perms,
                market,
                a.begin,
            )
            z = pd.DataFrame(ids, columns=["expert", "row", "t", "j"])
            z["rank_value"] = values
            rr = raw.loc[x.index].iloc[ids[:, 1]]
            for c in ["k", "proof", "clear", "agree", "wave", "rho1", "rho2", "same"]:
                z[c] = rr[c].to_numpy()
            require(
                (z.k.to_numpy() == b.tags.theme[z.t, z.j]).all()
                and (z.wave.to_numpy() == b.tags.wave[z.t, z.j]).all(),
                "全量提案与首次归属有差异",
            )
            parts.append(z.drop(columns="row"))
    frame = pd.concat(parts, ignore_index=True).sort_values(
        ["expert", "t", "rank_value", "j"],
        ascending=[True, True, False, True],
        ignore_index=True,
    )
    require(not frame.duplicated(["expert", "t", "j"]).any(), "候选重复")
    original = route(b, frame)
    require(np.array_equal(original, b.picks), "重新枚举没能匹配已有首选")
    require(not a.risk.all[frame.t, frame.j].any(), "风险股进入基础提案")
    table(out / "rows.parquet", frame)
    table(out / "spec.csv", book)
    info = dict(
        paths=int((original >= 0).sum()),
        n=len(frame),
        unique=len(frame.drop_duplicates(["t", "j"])),
        seconds=perf_counter() - tic,
        sha=digest(out / "rows.parquet"),
        rules=digest(out / "spec.csv"),
    )
    dump(out / "status.json", info)
    print(info, flush=True)


def rows(b):
    out = candidate_root()
    meta = json.loads((out / "status.json").read_bytes())
    require(
        digest(out / "rows.parquet") == meta["sha"]
        and digest(out / "spec.csv") == meta["rules"],
        "候选底稿变化",
    )
    require(pd.read_csv(out / "spec.csv").equals(b.book), "坐标错位")
    frame = pd.read_parquet(out / "rows.parquet")
    require(np.array_equal(route(b, frame), b.picks), "首选变化")
    return frame


@contextmanager
def rebuilt(b, picks, close=None, opened=None):
    a = b.a
    ac = b.tags
    if close is None:
        close = np.zeros_like(a.risk.all)
    if opened is None:
        opened = np.zeros_like(a.risk.morning)

    def proposals(*args, **kwargs):
        return ac, picks

    with (
        patch.object(ac, "series", picks),
        patch.object(bank, "load_candidates", proposals),
        patch.object(a.risk, "all", a.risk.all | close),
        patch.object(a.risk, "morning", a.risk.morning | opened),
        patch.object(a.p, "valid", a.p.valid & ~opened),
    ):
        current = bank.create(a, b.book)
        who, t = np.where(picks >= 0)
        j = picks[who, t]
        require(
            not a.risk.all[t + a.begin, j].any()
            and (ac.theme[t + a.begin, j] >= 0).all(),
            "原始归属无效或进入受限期",
        )
        ok = current.sold[who, t] >= 0
        require(not a.risk.morning[t[ok] + a.begin + 1, j[ok]].any(), "隔夜否决无效")
        require(
            np.array_equal(current.opening, b.opening, equal_nan=True)
            and np.array_equal(current.mark, b.mark, equal_nan=True),
            "风险修订改变了实际价格",
        )
        yield current


def experiments(b, prefix):
    sub = roster.directory() / prefix
    frame = rows(b)
    log = []
    for i, (label, (at_close, at_open)) in enumerate(enriched.exclusions(b.a, prefix)):
        destination = sub / str(i)
        picks = route(b, frame, at_close)
        step = dict(
            case=label,
            stage=i,
            different=int((picks != b.picks).sum()),
            frequency=int((picks >= 0).sum()),
        )
        print(step, flush=True)
        log.append(step)
        with rebuilt(b, picks, at_close, at_open) as current:
            if not i:
                require(
                    np.array_equal(current.sold, b.sold)
                    and np.allclose(current.curves, b.curves, equal_nan=True),
                    "重建的原始卖出日或路径变化",
                )
                continue
            match = enriched.folder(prefix) / "recent/signals.npz"
            if match.exists():
                with np.load(match) as raw:
                    require(
                        np.array_equal(raw["p" + str(i)], picks[list(enriched.KEYS)]),
                        "公告压力排序与另一实现不符",
                    )
            destination.mkdir(exist_ok=True, parents=True)
            np.savez_compressed(
                destination / "execution.npz", picks=picks, sold=current.sold
            )
            roster.evaluate(current, destination)
        del current
        gc.collect()
    table(sub / "cases.csv", pd.DataFrame(log))
    pieces = []
    for i, case in enumerate(enriched.CASES):
        where = sub / str(i) if i else roster.directory() / "base"
        v = pd.read_csv(where / "scores.csv")
        pieces.append(v.assign(case=case))
    table(sub / "summary.parquet", pd.concat(pieces, ignore_index=True))


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("stage", choices=("generate", "apply"))
    cli.add_argument("--prefix", default="verified", choices=("partial", "verified"))
    opts = cli.parse_args()
    init()
    with bg.active("lagged"):
        b = bank.restore("technical")
        if opts.stage == "generate":
            single(b)
        else:
            experiments(b, opts.prefix)


if __name__ == "__main__":
    main()
