"""时点重建。以已披露分项和概念指数历史在当日独立匹配，不读静态成分表。"""

import argparse
from contextlib import contextmanager
from time import perf_counter
from unittest.mock import patch

import json
import numpy as np
import pandas as pd
from numba import njit
from threadpoolctl import threadpool_limits
from .. import peers, receipts
from ..settings import OUT, require
from . import priority, links, panel, earnings, plans, sweep
from .common import ROOT, init, table, dump, digest

DIR = ROOT / "lagged"
FIELDS = "k same rho1 rho2 clear proof same_ret same_up witness1 witness2 own60 own20 supports sources ranked viafit".split()
FLOATS = ("rho1", "rho2", "same_ret", "same_up", "own60", "own20")


class Book:
    def __init__(self, p):
        path = earnings.DIR / "receipts.parquet"
        meta = json.loads((earnings.DIR / "summary.json").read_bytes())
        require(meta["sha256"] == digest(path), "财报发生变化")
        self.p = p
        q = pd.read_parquet(path)
        q["j"] = q.code.map(p.col).fillna(-1).astype(int)
        self.groups = {
            k: g.sort_values(["k", "bz_sales", "code"], ascending=[True, False, True])
            for k, g in q[q.valid].groupby("period")
        }
        self.cache = {}

    def by_day(self, day):
        period = receipts.window(day)
        data = self.groups[period]
        count = int((data.announced < day).sum())
        if (period, count) not in self.cache:
            approved = data[data.announced < day].copy()
            g = approved.groupby("k", sort=False)
            approved["size"] = g.k.transform("size")
            approved["rank"] = g.cumcount() + 1
            size = approved["size"].to_numpy()
            leader = (size >= 5) & (
                approved["rank"].to_numpy() <= np.minimum(3, (size + 9) // 10)
            )
            approved["grade"] = np.select(
                [approved.ratio >= 0.10, leader], [3, 2], default=1
            )
            index = approved[approved.j >= 0]
            matrix = np.zeros((len(self.p.codes), 323), np.int32)
            matrix[index.j, index.k] = (4 * index.id + index.grade).to_numpy(np.int32)
            self.cache = {(period, count): matrix}
        return self.cache[period, count]


@njit(cache=True)
def join(c60, c20, sales, live, valid):
    # 同一家公司可与三个指数同时有较强联动，最多取与最高值相差 0.10 以内的三项。
    n, m = c60.shape
    membership = np.zeros((n, m), np.uint8)
    count = np.zeros(m, np.int32)
    for j in range(n):
        if not valid[j]:
            continue
        first = second = third = -1
        one = two = three = -2.0
        for k in range(m):
            if not live[k]:
                continue
            if sales[j, k] % 4 >= 2:
                membership[j, k] |= 1
            if c20[j, k] < 0.25 or c60[j, k] < 0.40:
                continue
            x = c60[j, k]
            if x > one:
                one, two, three = x, one, two
                first, second, third = k, first, second
            elif x > two:
                two, three = x, two
                second, third = k, second
            elif x > three:
                third = k
                three = x
        for k in (first, second, third):
            if k >= 0 and c60[j, k] >= one - 0.10:
                membership[j, k] |= 2
        for k in range(m):
            if membership[j, k]:
                count[k] += 1
    return membership, count


@njit(cache=True)
def rows(
    t,
    idx,
    valid,
    ret,
    rv,
    ws,
    cols,
    times,
    bad,
    membership,
    count,
    c60,
    c20,
    sales,
    prices,
):
    n, kinds = membership.shape
    size = np.zeros(n, np.int16)
    for j in range(n):
        for k in range(kinds):
            if membership[j, k] and count[k] >= 4:
                size[j] += 1
    labels = np.zeros((n, 1 + int(size.max())), np.int16)
    for j in range(n):
        hit = 0
        for k in range(kinds):
            if membership[j, k] and count[k] >= 4:
                labels[j, hit] = k
                hit += 1
    out = np.zeros((len(idx), 16), np.float64)
    out[:, 0] = -1
    out[:, 8:10] = -1
    # 复用小数组，按触及的概念清零，避免后续证券继承前一证券的计数。
    total = np.zeros(kinds, np.int32)
    corp = np.zeros(kinds, np.int32)
    raw = np.zeros(kinds)
    green = np.zeros(kinds, np.int32)
    witness = np.full((kinds, 2), -1, np.int32)
    scores = np.full((kinds, 2), -2.0)
    opened = np.empty(kinds, np.int32)
    direct = np.zeros(kinds, np.int32)
    for i in range(len(idx)):
        j = idx[i]
        w = ws[t, j]
        if w < 0:
            continue
        age = t - times[w]
        nkeys = 0
        for h in cols[w]:
            if h < 0:
                break
            if h == j or not valid[t, h] or bad[t, h] >= times[w] or size[h] == 0:
                continue
            rho = priority.corr2(rv, t, j, h, 40)
            for m in range(size[h]):
                k = labels[h, m]
                if total[k] == 0:
                    opened[nkeys] = k
                    nkeys += 1
                total[k] += 1
                if membership[h, k] & 1:
                    corp[k] += 1
                    if rho >= 0.35:
                        direct[k] += 1
                raw[k] += ret[t, h]
                green[k] += int(ret[t, h] > 0)
                if rho > scores[k, 0]:
                    scores[k, 1] = scores[k, 0]
                    witness[k, 1] = witness[k, 0]
                    scores[k, 0] = rho
                    witness[k, 0] = h
                elif rho > scores[k, 1]:
                    scores[k, 1] = rho
                    witness[k, 1] = h
        best = (-1, -1, -1, -1, -3.0, -2.0, -1000.0, -10000)
        for m in range(nkeys):
            k = opened[m]
            backed = bool(membership[j, k] & 1)
            fitted = bool(membership[j, k] & 2)
            clear = (
                scores[k, 1] >= 0.35
                and age <= 60
                and (
                    fitted
                    or (direct[k] >= 2 and c60[j, k] >= 0.15 and c20[j, k] >= 0.15)
                )
            )
            key = (
                int(clear),
                int(backed),
                min(3, corp[k]),
                min(4, total[k]),
                scores[k, 1],
                float(c60[j, k]),
                prices[t - 1, k] / prices[t - 6, k] - 1,
                -int(k),
            )
            if (clear or backed) and key > best:
                best = key
                out[i, 0] = k
                out[i, 1] = total[k]
                out[i, 2] = scores[k, 0]
                out[i, 3] = scores[k, 1]
                out[i, 4] = clear
                out[i, 5] = sales[j, k]
                out[i, 6] = 100 * raw[k] / total[k]
                out[i, 7] = green[k] / total[k]
                out[i, 8] = witness[k, 0]
                out[i, 9] = witness[k, 1]
                out[i, 10] = c60[j, k]
                out[i, 11] = c20[j, k]
                out[i, 12] = corp[k]
                out[i, 13] = direct[k]
                out[i, 14] = backed
                out[i, 15] = fitted
            raw[k] = 0.0
            total[k] = corp[k] = green[k] = direct[k] = 0
            witness[k, 0] = witness[k, 1] = -1
            scores[k, 0] = scores[k, 1] = -2.0
    return out


def flow(p, waves, prices, folder, parts):
    start = perf_counter()
    reg = peers.registry(p, waves)
    ws, roles = links.link_map(
        reg.cols,
        reg.times,
        reg.mask,
        reg.invalid,
        np.array([k.bit_count() for k in range(16)]),
    )
    rv = priority.residual(p)
    valid = p.available & p.bounded & np.isfinite(p.ret)
    book = Book(p)
    market = p.market[: len(prices)]
    rc = np.full_like(prices, np.nan)
    rc[1:] = prices[1:] / prices[:-1] - market[1:, None] / market[:-1, None]
    log = []
    with threadpool_limits(1):
        for first, stop in parts:
            values = []
            for t in range(first, stop):
                idx = np.flatnonzero(valid[t])
                fiscal = book.by_day(p.days[t])

                def fit(n):
                    return np.ascontiguousarray(
                        links.normalized(rv[t - n : t])
                        @ links.normalized(rc[t - n : t]).T
                    )

                slow, fast = fit(60), fit(20)
                live = (
                    np.isfinite(prices[t])
                    & np.isfinite(prices[t - 60])
                    & np.isfinite(prices[t - 1])
                    & np.isfinite(prices[t - 6])
                )
                members, size = join(slow, fast, fiscal, live, valid[t])
                data = rows(
                    t,
                    idx,
                    valid,
                    p.ret,
                    rv,
                    ws,
                    reg.cols,
                    reg.times,
                    reg.invalid,
                    members,
                    size,
                    slow,
                    fast,
                    fiscal,
                    prices,
                )
                v = pd.DataFrame(data, columns=FIELDS)
                v.insert(0, "j", idx)
                v.insert(0, "t", t)
                v["wave"] = ws[t, idx]
                v["role"] = roles[t, idx]
                v["age"] = np.where(v.wave >= 0, t - reg.times[ws[t, idx]], -1)
                values.append(v)
            z = pd.concat(values, ignore_index=True)
            z = z.astype(
                {
                    k: (
                        "float32"
                        if k in FLOATS
                        else "int32"
                        if k in ("wave", "proof")
                        else "int16"
                    )
                    for k in z
                }
            )
            use = z.k >= 0
            clear = z.clear == 1
            good = z.ranked == 1
            require(
                np.array_equal(use, clear | good)
                and np.array_equal(good, z.proof % 4 >= 2),
                "财报与联动指向不符",
            )
            require(
                not ((z.same < 1) | (z.age < 1) | (z.age > 120))[use].any(),
                "无有效联动",
            )
            require(
                not ((z.same < 2) | (z.rho2 < 0.35 - 1.0e-6) | (z.age > 60))[
                    clear
                ].any(),
                "弱关联越级",
            )
            path = folder / f"attribution_{first}.parquet"
            table(path, z)
            log.append(
                dict(
                    first=first,
                    last=stop - 1,
                    rows=len(z),
                    linked=int(use.sum()),
                    verified=int(good.sum()),
                    overrule=int((clear & ~good).sum()),
                    clear=int(clear.sum()),
                    anchor=int((use & (z.supports > 0)).sum()),
                    sha256=digest(path),
                )
            )
            print(
                "lagged",
                first,
                int(use.sum()),
                int(good.sum()),
                round(perf_counter() - start, 1),
                flush=True,
            )
    qc = pd.DataFrame(log)
    table(folder / "chunks.csv", qc)
    info = qc.drop(columns=["first", "last", "sha256"]).sum().to_dict()
    dump(folder / "coverage.json", info)
    print(info, flush=True)


def overlay(old, new):
    require(
        np.array_equal(
            old[["t", "j", "wave", "role", "age"]],
            new[["t", "j", "wave", "role", "age"]],
        ),
        "同伴时间戳不一致",
    )
    for name in FIELDS:
        old[name] = new[name].to_numpy()
    # 此处的第二个确认要求同概念的至少一个有效同伴有可核对主营或规模证据。
    old["agree"] = ((new.k >= 0) & (new.supports > 0)).astype("int8")
    return old


@contextmanager
def alternate(a):
    before = a.ratios
    data = pd.read_parquet(earnings.DIR / "receipts.parquet", columns=["id", "ratio"])
    a.ratios = np.full(data.id.max() + 1, np.nan, np.float32)
    a.ratios[data.id] = data.ratio
    old = panel.block
    inventory = pd.read_csv(DIR / "chunks.csv").set_index("first")

    def replace(a, t, *args, **kwargs):
        path = DIR / f"attribution_{t}.parquet"
        require(digest(path) == inventory.loc[t, "sha256"], "重建成分文件变化")
        return overlay(old(a, t, *args, **kwargs), pd.read_parquet(path))

    try:
        with (
            patch.object(panel, "block", replace),
            patch.object(plans, "DIR", ROOT / "entries_lagged"),
        ):
            yield
    finally:
        a.ratios = before


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=("build", "plans", "sweep"))
    cli.add_argument(
        "--modes",
        nargs="+",
        default=["priority", "agree", "clear", "backed"],
        choices=["priority", "agree", "clear", "backed"],
    )
    cli.add_argument("--pool", default="all")
    cli.add_argument("--batch", type=int, default=128)
    cli.add_argument("--limit", type=int, default=0)
    opt = cli.parse_args()
    init()
    a = panel.assets()
    if opt.task == "build":
        prices = np.load(OUT / "concept_close.npy")
        flow(a.p, a.waves, prices, DIR, links.blocks(a.p))
    elif opt.task == "plans":
        with alternate(a):
            for mode in opt.modes:
                plans.create(a, mode, opt.pool)
    else:
        opt.kind = "lagged"
        opt.backend = "gpu"
        for mode in opt.modes:
            sweep.run(a, mode, opt)


if __name__ == "__main__":
    main()
