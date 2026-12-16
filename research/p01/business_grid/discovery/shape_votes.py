"""把当晚独立首选按形态汇总。所有统计基于信号日股票列，不传未来成交状态。"""

import argparse
from itertools import product
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange

from . import catalog_source as cs, guarded, nested, recipes, relearn as rl
from .common import init, table, dump, digest
from ..settings import require

DIR = guarded.DIR / "shape_consensus"
SETS = {
    "全部": tuple(range(18)),
    "转强": (0, 1, 5, 6, 7, 10, 16, 17),
    "回调": (2, 3, 4, 8, 9, 11, 12, 13, 14, 15),
    "强势": (0, 5, 6, 7, 8, 9, 10, 16),
    "承接": (1, 2, 3, 4, 11, 12, 13, 14, 15, 17),
    "低位": (1, 2, 3, 4, 12, 14),
}
PANELS = (*cs.MODES, "all")
SORT = (*recipes.SORT, "等票")
TYPES = ("第一票", "等形态", "总票数", "支持面")
MINIMA = (1, 2, 3, 4, 5, 6)
PRIMARY = ("all", "等票", "全部", "第一票", 3)


def setup():
    q = recipes.coordinates()
    require(
        len(q) == 18 * 3 * 3 * 4 * 8 * 8
        and tuple(q.ranking[:8]) == recipes.SORT
        and np.array_equal(q.setup, np.repeat(recipes.TYPES, len(q) // 18)),
        "底层方法顺序改变",
    )
    groups = np.zeros((len(SETS), len(recipes.TYPES)), bool)
    for i, items in enumerate(SETS.values()):
        groups[i, list(items)] = True
    return groups


def spec():
    entries = list(product(PANELS, SORT, SETS, TYPES, MINIMA))
    q = pd.DataFrame(entries, columns=["mode", "ranking", "group", "method", "minimum"])
    q.index.name = "id"
    return q.reset_index(), entries.index(PRIMARY)


@njit(cache=True)
def elect(hist, totals, groups, order, n):
    # 对单一证据与排序口径选出每个形态的赢家。
    leads = np.full(len(totals), -1, np.int32)
    for i in range(len(totals)):
        best = 0
        for s in range(n):
            count = hist[i, s]
            if count > best or (count and count == best and order[s] < order[leads[i]]):
                best = count
                leads[i] = s
    out = np.full((len(groups), 4), -1, np.int32)
    evidence = np.zeros((len(groups), 4), np.int32)
    for k in range(len(groups)):
        best = np.full((4, 4), -1, np.int64)
        for s in range(n):
            votes = spread = raw = weight = 0
            for i in range(len(totals)):
                if not groups[k, i] or not hist[i, s]:
                    continue
                raw += hist[i, s]
                weight += (hist[i, s] * 1000000) // totals[i]
                votes += int(leads[i] == s)
                spread += 1
            if raw == 0:
                continue
            for m in range(4):
                # 先比较主目标，再比较总票、代码。等形态法均按百万分之一向下取整。
                value = (
                    votes if m == 0 else weight if m == 1 else raw if m == 2 else spread
                )
                if value <= 0:
                    continue
                if value > best[m, 0] or (
                    value == best[m, 0]
                    and (
                        raw > best[m, 1]
                        or (raw == best[m, 1] and order[s] < best[m, 2])
                    )
                ):
                    best[m, 0] = value
                    best[m, 1] = raw
                    best[m, 2] = order[s]
                    out[k, m] = s
                    evidence[k, m] = votes if m == 0 else spread
    return out, evidence


@njit(cache=True, parallel=True)
def ballots(tape, groups, code_order, active):
    # tape 仅含各规则收盘时首选，最后一维是方法。不会因次日涨停、停牌而补选。
    days = tape.shape[0]
    menus = np.full((days, 5, 9, len(groups), 4), -1, np.int16)
    levels = np.zeros((days, 5, 9, len(groups), 4), np.int8)
    for t in prange(days):
        ids = np.full(len(code_order), -1, np.int32)
        codes = np.empty(len(ids), np.int32)
        order = np.empty(len(ids), np.int32)
        n = 0
        for u in range(4):
            for r in range(tape.shape[2]):
                j = tape[t, u, r]
                if j >= 0 and active[r] and ids[j] < 0:
                    codes[n] = j
                    order[n] = code_order[j]
                    ids[j] = n
                    n += 1
        if n == 0:
            continue
        totals = np.zeros((5, 9, 18), np.int32)
        hist = np.zeros((5, 9, 18, n), np.int32)
        for u in range(4):
            for r in range(tape.shape[2]):
                j = tape[t, u, r]
                if j < 0 or not active[r]:
                    continue
                s = ids[j]
                i = r // 2304
                k = r % 8
                for mode in (u, 4):
                    for turn in (k, 8):
                        hist[mode, turn, i, s] += 1
                        totals[mode, turn, i] += 1
        for mode in range(5):
            for k in range(9):
                picks, support = elect(hist[mode, k], totals[mode, k], groups, order, n)
                for b in range(len(groups)):
                    for method in range(4):
                        a = picks[b, method]
                        if a >= 0:
                            menus[t, mode, k, b, method] = codes[a]
                            levels[t, mode, k, b, method] = support[b, method]
    return menus, levels


def expand(menus, levels):
    accepted = levels[..., None] >= np.asarray(MINIMA)
    p = np.where(accepted, menus[..., None], np.int16(-1))
    return np.ascontiguousarray(p.reshape(len(menus), -1).T)


def independent(tape, groups, code_order, active):
    shapes = 18
    hs = np.zeros((5, 9, shapes, len(code_order)), np.int32)
    for i in range(4):
        cols = np.flatnonzero((tape[i] >= 0) & active)
        np.add.at(hs[i], (cols % 8, cols // 2304, tape[i, cols]), 1)
    hs[4] = hs[:4].sum(axis=0)
    hs[:, 8] = hs[:, :8].sum(axis=1)
    stocks = np.full((5, 9, len(groups), 4), -1, np.int16)
    strength = np.zeros_like(stocks)
    for m, k in product(range(5), range(9)):
        ids = np.flatnonzero(hs[m, k].sum(axis=0))
        if not len(ids):
            continue
        a = hs[m, k][:, ids]
        leader = np.zeros_like(a)
        sums = a.sum(axis=1)
        for r in np.flatnonzero(sums):
            at = np.lexsort((code_order[ids], -a[r]))[0]
            leader[r, at] = 1
        for g, use in enumerate(groups):
            h = a[use].astype(np.int64)
            counts = leader[use].sum(axis=0)
            total = h.sum(axis=0)
            different = (h > 0).sum(axis=0)
            ratio = (h * 1000000 // np.maximum(1, sums[use, None])).sum(axis=0)
            for w, values in enumerate((counts, ratio, total, different)):
                first = np.lexsort((code_order[ids], -total, -values))[0]
                if values[first]:
                    stocks[m, k, g, w] = ids[first]
                    strength[m, k, g, w] = counts[first] if w == 0 else different[first]
    return stocks, strength


def run(early, stage):
    tic = perf_counter()
    region = rl.STAGES[0 if early else 1]
    root = DIR / str(stage) / region
    source = cs.DIR / region
    with np.load(nested.read(source, "events.npz")) as f:
        days = f["days"]
        codes = f["codes"]
    matrix = np.load(nested.read(source, "picks.npy"), mmap_mode="r")
    require(
        matrix.shape == (3, 4, 41472, len(days)) and len(set(codes)) == len(codes),
        "首选底稿尺寸或证券错位",
    )
    ids = np.argsort(np.argsort(codes)).astype(np.int32)
    groups = setup()
    spec_table, primary = spec()
    table(root / "rules.csv", spec_table)
    mask = np.ones(matrix.shape[2], bool)
    out = []
    strengths = []
    selected = np.linspace(0, len(days) - 1, 12, dtype=int)
    for start in range(0, len(days), 96):
        tape = np.ascontiguousarray(
            matrix[stage - 1, :, :, start : start + 96].transpose(2, 0, 1)
        )
        pick, count = ballots(tape, groups, ids, mask)
        for t in selected:
            if start <= t < start + len(tape):
                row = t - start
                check, number = independent(tape[row], groups, ids, mask)
                require(
                    np.array_equal(check, pick[row])
                    and np.array_equal(number, count[row]),
                    "形态投票复核不符 " + str(days[t]),
                )
        out.append(pick)
        strengths.append(count)
        print(region, start, round(perf_counter() - tic, 2), flush=True)
    menu = np.concatenate(out)
    counts = np.concatenate(strengths)
    choices = expand(menu, counts)
    require(len(spec_table) == len(choices), "策略未对齐")
    np.savez_compressed(
        root / "daily.npz",
        picks=choices,
        winners=menu,
        support=counts,
        days=days,
        codes=codes,
    )
    dump(
        root / "audit.json",
        dict(
            rules=len(spec_table),
            primary=primary,
            proposals=int((choices >= 0).sum()),
            independent=days[selected].tolist(),
            files={k: digest(root / k) for k in ("rules.csv", "daily.npz")},
            source=digest(__file__),
        ),
    )
    print(
        region,
        stage,
        primary,
        choices.shape,
        int((choices[primary] >= 0).sum()),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--early", action="store_true")
    cli.add_argument("--stage", type=int, choices=(1, 2, 3), default=2)
    args = cli.parse_args()
    init()
    run(args.early, args.stage)


if __name__ == "__main__":
    main()
