"""固定个股八维参数，把每个原始买卖坐标与另一分类的相同坐标对齐。独立复算全表。"""

import json
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange

from . import by_strategy as ds, design, events, kernel, search
from .attribution import CORE
from .settings import OUT, check, csv, require

INDICATORS = (
    "count",
    "higher",
    "equal",
    "lower_dd",
    "higher_win",
    "stronger",
    "both_80",
    "stronger_both_80",
    "training_both",
    "later_higher",
    "n26_both",
    "last_higher",
    "positive",
    "sum_log_diff",
    "sum_dd_diff",
    "sum_win_diff",
    "early_higher",
    "later_both80_higher",
)


@njit(cache=True, parallel=True)
def matrix(
    values, bmap, smap, offset, entries, leave, flat, base_eq, base_dd, base_win
):
    ng, ns = len(entries) - 1, len(leave) - 1
    vals = np.empty((ng, ns, 5))
    buys = np.full((ng, ns, 5), -1, np.int32)
    sells = np.full_like(buys, -1)
    count = np.zeros((ng, ns, 3), np.int64)
    for r in prange(ng * ns):
        z = r // ns
        k = r % ns
        vals[z, k, 0] = vals[z, k, 1] = vals[z, k, 3] = vals[z, k, 4] = -1.0
        vals[z, k, 2] = -1.0e9
        for i in range(entries[z], entries[z + 1]):
            b = bmap[i]
            for pos in range(leave[k], leave[k + 1]):
                j = flat[pos]
                eq, dd, tr, mid, n, w, early, _, m25, _ = values[b, smap[j]]
                risk = n >= 80 and dd <= base_dd + 1.0e-12
                better = eq > base_eq + 1.0e-10
                higher = risk and better and w >= base_win * n - 1.0e-9
                count[z, k, 0] += int(higher)
                count[z, k, 1] += int(early >= 40)
                count[z, k, 2] += int(better)
                scores = (
                    eq,
                    tr if early >= 40 else -1.0,
                    min(np.cbrt(tr), mid / tr) if early >= 40 and m25 >= 10 else -1.0e9,
                    eq if risk else -1.0,
                    eq if higher else -1.0,
                )
                for h in range(5):
                    if scores[h] > vals[z, k, h]:
                        vals[z, k, h] = scores[h]
                        buys[z, k, h] = i + offset
                        sells[z, k, h] = j
    return vals, buys, sells, count


@njit(cache=True, parallel=True)
def versus(first, bi, si, second, bj, sj, entries, leave, flat):
    ng, ns = len(entries) - 1, len(leave) - 1
    out = np.zeros((ng, ns, 18))
    for r in prange(ng * ns):
        z, k = r // ns, r % ns
        row = out[z, k]
        for i in range(entries[z], entries[z + 1]):
            for pos in range(leave[k], leave[k + 1]):
                j = flat[pos]
                a = first[bi[i], si[j]]
                b = second[bj[i], sj[j]]
                win1 = a[5] / max(a[4], 1.0)
                win2 = b[5] / max(b[4], 1.0)
                higher = b[0] > a[0] + 1.0e-10
                lower = b[1] < a[1] - 1.0e-12
                ahead = win2 > win1 + 1.0e-12
                better = (
                    higher
                    and b[1] <= a[1] + 1.0e-12
                    and win2 >= win1 - 1.0e-12
                    and min(a[4], b[4]) > 0
                )
                enough = min(a[4], b[4]) >= 80.0
                early = min(a[6], b[6]) >= 40.0
                last = min(a[4] - a[6] - a[8], b[4] - b[6] - b[8]) >= 10
                later = b[0] / b[2] > a[0] / a[2] + 1.0e-10
                row[0] += 1
                row[1] += int(higher)
                row[2] += int(abs(b[0] - a[0]) <= 1.0e-10)
                row[3] += int(lower)
                row[4] += int(ahead)
                row[5] += int(better)
                row[6] += int(enough)
                row[7] += int(enough and better)
                row[8] += int(early)
                row[9] += int(early and later)
                row[10] += int(last)
                row[11] += int(last and (b[0] / b[3] > a[0] / a[3] + 1.0e-10))
                row[12] += int(b[0] > 1.0 + 1.0e-10)
                row[13] += np.log(b[0] / a[0])
                row[14] += b[1] - a[1]
                row[15] += win2 - win1
                row[16] += int(early and b[2] > a[2] + 1.0e-10)
                row[17] += int(enough and later)
    return out


def setup(a, mode, b, s):
    x = events.tape(a, mode)
    comp, bid, binv, sid, sinv = kernel.compress(x, b, s)
    folder = search.GRID / f"strategy_base_{mode}"
    with np.load(folder / "maps.npz") as maps:
        require(
            np.array_equal(bid[binv], maps["buys"])
            and np.array_equal(sid[sinv], maps["sells"]),
            "路径映射不一致",
        )
    info = json.loads((folder / "done.json").read_bytes())
    ref = ds.LAYERS / mode / "default.npz"
    if not ref.is_file():
        ref = ds.LAYERS / ("inspection_" + mode) / "default.npz"
    _, data = ds.read_part(ref)
    return comp, binv, sinv, info, data


def segment(state, span):
    comp, bmap, smap, info, expected = state
    uniq, inv = np.unique(bmap[span], return_inverse=True)
    return kernel.batch(comp[0][uniq], *comp[1:]), inv, smap


def audit(table, mode, span, entries, leave, flat, ref, baseline):
    got = matrix(
        *table,
        entries[span.start],
        entries[span.start : span.stop + 1] - entries[span.start],
        leave,
        flat,
        baseline.equity,
        baseline.dd,
        baseline.win,
    )
    for key, actual in zip(("score", "buy", "sell", "counts"), got, strict=True):
        original = ref[key][span]
        if key == "score":
            valid = np.allclose(original, actual, rtol=1.0e-12, atol=1.0e-12)
        else:
            valid = np.array_equal(original, actual)
        if not valid:
            where = np.argwhere(original != actual)
            raise AssertionError(
                f"{mode} {span} {key} CPU与GPU不符 {len(where)} {where[:2]}"
            )
    return got[3].sum(axis=(0, 1))


def main():
    check()
    start = perf_counter()
    a = events.assets()
    events.with_book(a, "base")
    b, s = design.grid("strategy")
    baseline = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"]
    entries, leave, flat = ds.categories(b, s)
    states = {mode: setup(a, mode, b, s) for mode in CORE}
    measures = {mode: [] for mode in CORE[1:]}
    checked = {mode: np.zeros(3, np.int64) for mode in CORE}
    startid = 0
    groups = ds.DIMS[0]
    while startid < groups:
        stop = min(groups, startid + (4 if startid < 308 else 360))
        span = slice(startid, stop)
        mark = slice(entries[startid], entries[stop])
        segmented = entries[startid : stop + 1] - entries[startid]
        first = segment(states["online"], mark)
        checked["online"] += audit(
            first, "online", span, entries, leave, flat, states["online"][4], baseline
        )
        for mode in CORE[1:]:
            row = segment(states[mode], mark)
            checked[mode] += audit(
                row, mode, span, entries, leave, flat, states[mode][4], baseline
            )
            measures[mode].append(versus(*first, *row, segmented, leave, flat))
            del row
        del first
        if startid % 32 == 0:
            print(startid, groups, round(perf_counter() - start, 1), flush=True)
        startid = stop
    for mode, state in states.items():
        info = state[3]
        require(checked[mode].tolist() == [info[k] for k in ds.SIDES], "独立计数不符")
    detail = []
    for mode, parts in measures.items():
        data = np.concatenate(parts)
        q = pd.DataFrame(data.reshape(-1, len(INDICATORS)), columns=INDICATORS)
        q["mode"] = mode
        for ix, key in [(0, "pool"), (1, "gate"), (6, "legacy")]:
            q[key] = np.repeat(b[entries[:-1], ix].astype(int), ds.DIMS[1])
        q["sell"] = np.tile(np.arange(ds.DIMS[1]), ds.DIMS[0])
        require(q["count"].sum() == len(b) * len(s), "参数覆盖不完整")
        detail.append(q)
    d = pd.concat(detail, ignore_index=True)
    d.to_parquet(OUT / "paired_detail.parquet", index=False)
    summary = d.groupby("mode")[list(INDICATORS)].sum().reset_index()
    bypair = (
        d.groupby(["mode", "legacy", "gate", "sell"])[list(INDICATORS)]
        .sum()
        .reset_index()
    )
    csv("paired_by_strategy.csv", bypair)
    csv("paired_totals.csv", summary)
    print(summary.to_string(index=False), flush=True)


if __name__ == "__main__":
    main()
