"""名次和现金比例组合的全体重启，识别孤立参数。"""

from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    bank,
    guarded,
    nested,
    rank_choose as ch,
    rank_proof as proof,
    rank_records as rec,
    rank_train as tr,
    single_rank as sr,
    utility,
)
from .common import init, dump, digest, table
from ..settings import require

DIR = sr.DIR / "all"


def plane(q):
    n = len(q)
    base = pd.read_csv(guarded.DIR / "fixed/controls.csv")
    return pd.DataFrame(
        dict(
            idx=np.tile(np.arange(n), len(tr.VERSIONS)),
            plan=np.tile(q.plan, len(tr.VERSIONS)),
            version=np.repeat(np.arange(len(tr.VERSIONS)), n),
        )
    ), utility.annotate(base[base.algo == "online"]).set_index("begin")


def active(q, source, radio):
    index = q[["group", "gate"]].to_numpy(np.int32)
    p = sr.prepare(index, source["order"], source["flags"], 0)
    r = sr.prepare(index, source["order"], source["flags"], 1)
    mask, high = tr.masks(source["days"], radio)
    before = source["args"][-2]
    info = source["args"][:4]
    n = source["args"][-1]
    require(p.shape[1] == n and p.shape == r.shape, "轨迹长度错误")
    return (p, r), mask, high, before, n, info


def simulate(q, source, radio, years):
    (p, r), mask, high, before, n, info = active(q, source, radio)
    days = source["days"]
    rows = []
    for yr in years:
        start = max(0, days.searchsorted(str(yr) + "0101") - 1) + before
        for i in range(len(mask)):
            plan = np.where(mask[i], r[:, before:], p[:, before:])
            if before:
                plan = np.pad(plan, ((0, 0), (before, 0)), constant_values=-1)
            large = np.broadcast_to(np.r_[np.ones(before, bool), high[i]], plan.shape)
            raw = tr.simulate(plan, large, *info, start, n)
            values = bank.observe(*raw, 0, n - start)
            rows.append(values)
            del raw
    return np.stack(rows).reshape(len(years), len(mask), len(q), 4)


def local(q, grades):
    n = np.zeros_like(grades)
    min0 = np.zeros_like(grades)
    counts = np.zeros_like(grades)
    axes = []
    for kind, ix, subset in ch.axes(q):
        v = grades[ix]
        source = pd.DataFrame(np.where(v <= -1e7, np.nan, v).reshape(len(ix), -1))
        curves = []
        for dim, labels in subset:
            typical = source.groupby(labels, sort=False).transform("median").to_numpy()
            curves.append(typical)
            axes.append(
                dict(family=kind, axis=dim, n=len(ix), groups=len(np.unique(labels)))
            )
        results = np.stack(curves)
        n[ix] = np.mean(results, axis=0).reshape(v.shape)
        min0[ix] = np.min(results, axis=0).reshape(v.shape)
        counts[ix] = (results > 0).sum(axis=0).reshape(v.shape) / len(subset)
    return n, min0, counts, pd.DataFrame(axes)


def main():
    init()
    tic = perf_counter()
    q = ch.metadata()
    labels, benchmark = plane(q)
    radio = proof.clock()
    original = pd.read_parquet(nested.read(tr.DIR / "records", "population.parquet"))
    arrays = []
    years = np.arange(2018, 2027)
    for early, span in [(True, years[:4]), (False, years[4:])]:
        meta, src = rec.source(early)
        require(np.array_equal(meta.plan, q.plan), "方法次序不一致")
        raw = simulate(q, src, radio, span)
        old = original[original.begin.eq(span[0])].sort_values(["version", "idx"])
        require(
            np.allclose(old[bank.DAILY], raw[0].reshape(-1, 4), atol=1e-10, rtol=1e-10),
            "起始重放差异",
        )
        arrays.append(raw)
        print(early, raw.shape, round(perf_counter() - tic, 1), flush=True)
        del src
    stacked = np.concatenate(arrays)
    guide = pd.concat([labels.assign(begin=yr) for yr in years], ignore_index=True)
    grid = pd.DataFrame(stacked.reshape(-1, 4), columns=bank.DAILY)
    grid[["n", "w"]] = grid[["n", "w"]].astype(int)
    grid["win"] = grid.w / grid.n.replace(0, np.nan)
    grid = utility.annotate(pd.concat([guide, grid], axis=1))
    for col in utility.CHOICES:
        grid["delta_" + col] = grid[col] - grid.begin.map(benchmark[col])
    basis = grid.combined.to_numpy().reshape(stacked.shape[:-1]).transpose(2, 1, 0)
    scaled = (
        grid.delta_combined.fillna(grid.combined)
        .to_numpy()
        .reshape(stacked.shape[:-1])
        .transpose(2, 1, 0)
    )
    n, minimum, count, axes = local(q, scaled)
    for k, vec in [("neighbor", n), ("lower", minimum), ("positive", count)]:
        grid[k] = vec.transpose(2, 1, 0).ravel()
    result = labels.copy()
    for k, vec in [
        ("actual", scaled),
        ("neighbor", n),
        ("worst", minimum),
        ("raw_score", basis),
    ]:
        for tag, range0 in [("early", slice(0, 4)), ("recent", slice(4, 9))]:
            z = vec[:, :, range0]
            result[k + "_" + tag + "_mean"] = z.mean(axis=-1).T.ravel()
            result[k + "_" + tag + "_min"] = z.min(axis=-1).T.ravel()
    table(DIR / "population.parquet", grid)
    table(DIR / "summary.parquet", result)
    table(DIR / "axes.csv", axes)
    dump(
        DIR / "audit.json",
        dict(
            size=len(grid),
            files={
                f: digest(DIR / f)
                for f in ("population.parquet", "summary.parquet", "axes.csv")
            },
        ),
    )
    print(len(grid), round(perf_counter() - tic, 2), flush=True)


if __name__ == "__main__":
    main()
