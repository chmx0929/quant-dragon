"""展开可选概念时，量价绑定股票，概念强度、联动与退出证据绑定到每一种归属。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd

from . import (
    decision_labels as dl,
    decision_set as ds,
    exits,
    lagged,
    nested,
    panel,
    risk_candidates as rc,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = dl.DIR / "contracts"
DIRECT = {
    "theme": "k",
    "theme_n": "same",
    "corr_best": "rho1",
    "corr_second": "rho2",
    "companions": "same_ret",
    "participation": "same_up",
    "proof": "proof",
    "clear": "clear",
    "own60": "own60",
    "own20": "own20",
    "supports": "supports",
    "sources": "sources",
    "ranked": "ranked",
    "viafit": "viafit",
}


def variants(a, original, lab):
    x = original.copy()
    k = lab.k.to_numpy()
    t = x.t.to_numpy()
    require(np.array_equal(lab[["t", "j"]], x[["t", "j"]]), "原股票日期错位")
    original_k = x.theme.to_numpy(copy=True)
    changed = original_k != k
    for key, other in DIRECT.items():
        col = x[key].to_numpy(copy=True)
        col[changed] = lab[other].to_numpy()[changed]
        x[key] = col
    x["verified"] = x.ranked.astype(x.verified.dtype)
    x["major"] = x.proof.mod(4).eq(3).astype(x.major.dtype)
    x["front"] = x.proof.mod(4).eq(2).astype(x.front.dtype)
    x["agreed"] = x.supports.gt(0).astype(x.agreed.dtype)
    x["endorsed"] = x.verified.astype(x.endorsed.dtype)
    x["ratio"] = a.ratios[x.proof.to_numpy() // 4]
    for name in panel.CONCEPT:
        x["c_" + name] = a.concept[name][t, k]
    require(
        ((x.major + x.front) == x.verified).all()
        and ((x.clear == 1) | (x.verified == 1)).all()
        and x.theme_n.ge(1).all(),
        "无有效归属",
    )
    require(
        np.allclose(
            x.loc[~changed, ["ratio", *["c_" + n for n in panel.CONCEPT]]],
            original.loc[~changed, ["ratio", *["c_" + n for n in panel.CONCEPT]]],
            equal_nan=True,
            rtol=1.0e-7,
            atol=1.0e-7,
        ),
        "原概念特征变动",
    )
    # 重新计算财报同伴及证明强度。见证人明细按候选记录索引保存到 witnesses.parquet。
    return x.drop(columns=["witness1", "witness2"]), changed


def prepare():
    tic = perf_counter()
    root = DIR
    root.mkdir(exist_ok=True, parents=True)
    with dl.dl.separate():
        q = dl.ul.get()
        (lab,) = dl.ul.read(q, False)
    keys = q.key.to_numpy(np.int32)[lab.row.to_numpy()]
    require((np.diff(keys) >= 0).all(), "概念次序改变")
    full = ds.ft.load("recent")
    x = full.points.iloc[keys].reset_index(drop=True)
    del full.points
    with rc.base(False) as (b, rows, prior):
        del rows, prior
        a = b.a
        require(
            np.array_equal(full.days, b.dates)
            and np.array_equal(full.codes, a.p.codes),
            "上下期轴错位",
        )
        with lagged.alternate(a):
            changed_points, changed = variants(a, x, lab)
        del x
        x = changed_points
        print(
            "expanded",
            len(keys),
            int(changed.sum()),
            round(perf_counter() - tic, 2),
            flush=True,
        )
        table(root / "points.parquet", x)
        ev = full.event[keys]
        use = ev >= 0
        order = np.flatnonzero(use)
        event = np.full(len(keys), -1, np.int32)
        event[use] = np.arange(len(order))
        memo = exits.arrays(a)
        require(
            np.array_equal(
                memo.settled.opening[a.begin : a.stop], full.opening, equal_nan=True
            )
            and np.array_equal(
                memo.settled.mark[a.begin : a.stop], full.mark, equal_nan=True
            ),
            "价格复核不符",
        )
        records = x[["t", "j", "theme", "wave"]].to_numpy(np.int32)
        g = exits.spec_array(full.exits)
        mmap = np.lib.format.open_memmap(
            root / "sales.npy", mode="w+", dtype=np.int16, shape=(len(order), len(g))
        )
        checks = 0
        for i in range(0, len(order), 15000):
            j = order[i : i + 15000]
            sale = exits.dates(records[j], g, memo.state)
            require(
                (sale >= records[j, 0, None] + 2).all() and (sale <= a.stop).all(),
                "卖点早于T+1或报价越界",
            )
            sale -= a.begin
            known = ~changed[j]
            require(
                np.array_equal(sale[known], full.sales[ev[j[known]]]), "原卖出时点变化"
            )
            checks += int(known.sum()) * len(g)
            mmap[i : i + len(j)] = sale
            if i % 120000 == 0:
                print(i, len(order), checks, round(perf_counter() - tic, 2), flush=True)
        mmap.flush()
        del mmap
    full.points = x
    eligible, rank = ds.rb.stocks(full)
    with np.load(nested.read(ds.rb.DIR / "recent", "eligibility.npz")) as f:
        flags = f["features"][:, keys]
        mask = ~changed
        require(
            np.array_equal(f["eligible"][:, keys[mask]], eligible[:, mask])
            and np.array_equal(f["score"][:, keys[mask]], rank[:, mask]),
            "候选原打分或可见状态发生变化",
        )
    table(root / "lines.csv", ds.lm.windows())
    np.savez_compressed(
        root / "cases.npz",
        keys=keys,
        changed=changed,
        event=event,
        levels=full.levels[keys],
        eligible=eligible,
        flags=flags,
        rank=rank,
    )
    dump(
        root / "audit.json",
        dict(
            code=digest(__file__),
            market=digest(ds.ft.DIR / "recent" / "audit.json"),
            labels=digest(dl.dl.DIR / "summary.json"),
            inspected=checks,
            rows=len(keys),
            contracts=len(order),
            files={
                f: digest(root / f)
                for f in ("points.parquet", "sales.npy", "cases.npz", "lines.csv")
            },
        ),
    )
    print(len(keys), len(order), checks, round(perf_counter() - tic, 2), flush=True)


def load(z):
    with np.load(nested.read(DIR, "cases.npz")) as f:
        z.keys, z.changed, z.event, z.levels = (
            f["keys"],
            f["changed"],
            f["event"],
            f["levels"],
        )
        z.allowed, z.flags, z.scores = f["eligible"], f["flags"], f["rank"]
    z.regular = z.regular[:, z.keys]
    z.points = pd.read_parquet(nested.read(DIR, "points.parquet"))
    z.daysnum = z.points.intra.to_numpy(np.int32)
    z.sales = np.load(nested.read(DIR, "sales.npy"), mmap_mode="r")
    z.values, z.offset, z.axis = None, None, None
    return z


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    init()
    prepare()


if __name__ == "__main__":
    main()
