"""不把选股因子误作成交约束。替换个股条件，重新形成前后期学习账户。"""

from contextlib import contextmanager
from time import perf_counter
import argparse
import json
import numpy as np
import pandas as pd
from numba import njit
from . import (
    allocations,
    bank,
    blend_grid as bg,
    confirm_menu as cm,
    continuity as ct,
    continuity_variants as cv,
    lagged,
    links,
    menu_cases as mc,
    month_shuffle as ms,
    panel,
    period_bank as pb,
    rank_slots as slots,
    recipes,
    universal_links as ul,
)
from ..settings import require
from .common import init, table, dump, digest

DIR = ct.DIR / "nominal"
CASES = (
    "原设定",
    "无成交额线",
    "无最低股价",
    "无额与价",
    "不分市值",
    "无额与市值",
    "无价与市值",
    "无额价市值",
    "无个股质量门",
)


def options(x):
    profiles = []
    n = len(x)
    for mask in range(8):
        v = np.ones((n, 4), np.bool_)
        if not mask & 1:
            v[:, 1] &= x.amount.to_numpy() >= 1.0
            v[:, 2] &= x.amount.to_numpy() >= 0.7
            v[:, 3] &= x.amount.to_numpy() >= 1.0
        if not mask & 2:
            v[:, 1] &= x.price.to_numpy() >= 3.0
            v[:, 2] &= x.price.to_numpy() > 2.0
        if not mask & 4:
            v[:, 2] &= x.mv.to_numpy() <= 800
            v[:, 3] &= x.mv.to_numpy() <= 1500
        v[:, 1] &= x.r1.to_numpy() < 9.8
        v[:, 2] &= x.weak.to_numpy() == 0
        v[:, 3] &= (x.weak.to_numpy() == 0) & (x.strong.to_numpy() == 1)
        profiles.append(v)
    profiles.append(np.ones((n, 4), np.bool_))
    require(np.array_equal(profiles[0], recipes.filters(x)[0]), "原质量条件变动")
    return np.stack(profiles)


@njit(cache=True)
def update(picks, begin, entries, values, axis, quality, stages):
    best = np.full(picks.shape[:3], -np.inf, np.float32)
    current = -1
    for i in range(len(entries)):
        r, ix, t, j = entries[i]
        if current != t:
            best[:] = -np.inf
            current = t
        k = axis[r, 1]
        for v in range(len(quality)):
            if quality[v, ix, k]:
                for u in range(stages.shape[1]):
                    if stages[ix, u] and values[i] > best[v, u, r]:
                        best[v, u, r] = values[i]
                        picks[v, u, r, t - begin] = j


@contextmanager
def data(early):
    if early:
        with pb.past() as b:
            yield b
    else:
        with bg.active("lagged"):
            yield bank.restore("technical")


def reference(early, i):
    name = (
        pb.ROOT / str(i) / "series.npz"
        if early
        else slots.source("verified/" + str(i)) / "execution.npz"
    )
    with np.load(name) as src:
        return src["picks"], src["sold"]


def catalog(early):
    started = perf_counter()
    dest = DIR / ("past" if early else "recent")
    dest.mkdir(parents=True, exist_ok=True)
    with data(early) as b, lagged.alternate(b.a):
        a = b.a
        stages = ms.eligibility(a)
        axis = ul.axes(b.book)
        picks = np.full((len(CASES), 3, *b.size), -1, np.int16)
        masks = axis[:, [5, 0, 1, 2, 3, 4]]
        total = 0
        for start, stop in links.blocks(a.p):
            raw = panel.block(a, start)
            x = panel.aligned(a, raw, "priority")
            z = raw.loc[x.index]
            t, j = x.t.to_numpy(), x.j.to_numpy()
            if len(t) == 0:
                continue
            require(
                t[0] >= start
                and t[-1] < stop
                and ((t[1:] > t[:-1]) | ((t[1:] == t[:-1]) & (j[1:] > j[:-1]))).all(),
                "日内排序错误",
            )
            flags = np.stack(
                [
                    panel.basic(z, name)
                    for name in ("priority", "agree", "clear", "backed")
                ],
                axis=1,
            )
            quality = options(x)
            allowed = np.stack([~cut[t, j] for cut, _ in stages], axis=1)
            features = recipes.shapes(x)
            theme = recipes.filters(x)[1]
            score = recipes.ranks(x)
            ids, v = mc.members(
                t,
                j,
                flags,
                features,
                quality[-1],
                theme,
                score,
                masks,
                b.tags.gates,
                a.begin,
            )
            require(
                (np.diff(ids[:, 2]) >= 0).all() and np.isfinite(v).all(), "原始排序错误"
            )
            update(picks, a.begin, ids, v, axis, quality, allowed)
            if total == 0 or stop == a.stop:
                for k in range(len(CASES)):
                    r = k % 3
                    reference_raw = cm.choose(
                        t - a.begin,
                        j,
                        features,
                        quality[k] & allowed[:, r : r + 1],
                        theme,
                        score,
                        b.tags.gates,
                        flags,
                        axis,
                    )
                    cut = slice(start - a.begin, stop - a.begin)
                    require(
                        np.array_equal(reference_raw[:, cut], picks[k, r, :, cut]),
                        "按日直接选取不同",
                    )
            total += len(ids)
        for k in range(3):
            require(
                np.array_equal(picks[0, k], reference(early, k + 1)[0]),
                "主方案首选不同",
            )
        np.savez_compressed(dest / "catalog.npz", picks=picks, days=b.dates)
        dump(
            dest / "audit.json",
            dict(candidates=total, labels=CASES, sha=digest(dest / "catalog.npz")),
        )
        print(
            "verified",
            early,
            total,
            (picks >= 0).sum(axis=(2, 3)).tolist(),
            round(perf_counter() - started, 2),
            flush=True,
        )


def rebuild(b, early, keys):
    tic = perf_counter()
    dest = DIR / ("past" if early else "recent")
    require(
        digest(dest / "catalog.npz")
        == json.loads((dest / "audit.json").read_bytes())["sha"],
        "计划已变",
    )
    with np.load(dest / "catalog.npz") as src:
        require(np.array_equal(src["days"], b.dates), "日历变化")
        picks = src["picks"]
    options = ms.eligibility(b.a)
    rows = []
    for i in keys:
        name = CASES[i]
        bundles = []
        for k, (close, morning) in enumerate(options):
            with mc.rebuilt(b, picks[i, k], close, morning) as cur:
                if i == 0:
                    require(
                        np.array_equal(reference(early, k + 1)[1], cur.sold),
                        "原卖点不同",
                    )
                bundles.append(allocations.series(cur))
        if early:
            f = dest / (str(i) + ".npz")
            np.savez_compressed(
                f,
                nav=np.stack([r[0] for r in bundles]),
                n=np.stack([r[1] for r in bundles]),
                w=np.stack([r[2] for r in bundles]),
            )
            dump(f.with_suffix(".json"), dict(sha=digest(f)))
        else:
            f = DIR / "past" / (str(i) + ".npz")
            require(
                json.loads(f.with_suffix(".json").read_bytes())["sha"] == digest(f),
                "预热数据变化",
            )
            with np.load(f) as src:
                prior = list(zip(src["nav"], src["n"], src["w"], strict=True))
            with mc.rebuilt(b, picks[i, 1], *options[1]) as cur:
                record = cv.capture(cur, bundles, prior, dest / str(i), i, name, None)
                rows.append(record)
                print(
                    name,
                    record.loc[record.algo.eq("c105"), "equity"].round(3).to_list(),
                    flush=True,
                )
        print(i, early, round(perf_counter() - tic, 2), flush=True)
    if not early:
        table(DIR / "comparison.csv", pd.concat(rows, ignore_index=True))


def main():
    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("action", choices=["catalog", "run"])
    cli.add_argument("--early", action="store_true")
    opt = cli.parse_args()
    if opt.action == "catalog":
        catalog(opt.early)
    else:
        with data(opt.early) as b:
            rebuild(b, opt.early, range(len(CASES)))


if __name__ == "__main__":
    main()
