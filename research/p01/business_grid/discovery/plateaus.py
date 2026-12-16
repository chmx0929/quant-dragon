"""四个条件各一档的邻域诊断和 2021 年末按历史选参。"""

from time import perf_counter
import argparse
from types import SimpleNamespace

import numpy as np
import pandas as pd

from . import guarded, joint_state as js, market_grid as mg, nested, utility
from .common import digest, dump, init, table
from ..settings import require


DIR = js.DIR.parent / "plateaus"
AXES = tuple(np.asarray(v) for v in [mg.SCORE, mg.COUNT, js.jg.WIDTHS, js.jg.WIDTHS])
DEFAULT = (50, 80, 10, 10)
DIMS = tuple(len(v) for v in AXES)
ORIGIN = tuple(int(np.searchsorted(k, j)) for k, j in zip(AXES, DEFAULT, strict=True))


def label(idx):
    return tuple(int(k[i]) for k, i in zip(AXES, idx, strict=True))


def inputs():
    catalogue = pd.read_csv(nested.read(js.DIR, "cases.csv"))
    spec = catalogue[catalogue.study == "grid"].sort_values(["hot", "limit"])
    keys = spec.key.drop_duplicates().tolist()
    code = pd.Index(keys).get_indexer(spec.key).reshape(*DIMS[:2])
    paths = pd.read_csv(nested.read(js.DIR, "pairs.csv"))
    require(
        np.array_equal(
            paths.to_numpy(),
            np.stack(np.meshgrid(*AXES[2:], indexing="ij"), -1).reshape(-1, 2),
        )
        and np.array_equal(
            spec[["hot", "limit"]].to_numpy(),
            np.stack(np.meshgrid(*AXES[:2], indexing="ij"), -1).reshape(-1, 2),
        ),
        "窗口或市场顺序不符",
    )
    data = None
    for i, key in enumerate(keys):
        with np.load(nested.read(js.DIR / key, "scores.npz")) as f:
            if not i:
                states, algos, dates = [f[k] for k in ("labels", "methods", "years")]
                data = np.empty(
                    (len(keys), len(states), len(algos), len(dates), *DIMS[2:], 4),
                    np.float64,
                )
            require(
                np.array_equal(f["labels"], states)
                and np.array_equal(f["methods"], algos)
                and np.array_equal(f["years"], dates),
                "起点或开关错位",
            )
            raw = f["scores"]
            data[i] = raw.transpose(1, 2, 3, 0, 4).reshape(data.shape[1:])
    require(
        np.array_equal(dates, np.arange(2018, 2027)) and np.isfinite(data).all(),
        "记录缺失",
    )
    return SimpleNamespace(
        raw=data, labels=states, algos=algos, years=dates, keys=keys, lookup=code
    )


def surfaces(raw):
    n, w, nav, dd = np.moveaxis(raw, -1, 0)
    income = np.log2(np.maximum(nav, 1.0e-30))
    rest = 10.0 * ((w - 0.5 * n) / (n + 20.0) - dd)
    valid = (n > 0) & (nav > 0)
    utility_grid = np.where(valid, income + rest, -1.0e8)
    past = np.where(
        valid[:4],
        income[:4] / np.arange(4.0, 0.0, -1.0)[:, None, None, None, None] + rest[:4],
        -1.0e8,
    ).mean(0)
    return utility_grid, past


def choose(scores, anchor):
    best = scores.max()
    options = np.argwhere(scores == best)
    dist = np.abs(options - np.array(anchor)).sum(1)
    return tuple(int(x) for x in options[int(dist.argmin())])


def neighborhood(scores):
    w = np.lib.stride_tricks.sliding_window_view(scores, (3,) * scores.ndim)
    x = w.reshape(*w.shape[: scores.ndim], -1)
    return np.median(x, axis=-1)


def inner(scores):
    return tuple(q + 1 for q in choose(neighborhood(scores), np.array(ORIGIN) - 1))


def cube(a, k):
    return a[tuple(slice(j - 1, j + 2) for j in k)]


def selected(quality, prior):
    return {
        "原位": ORIGIN,
        "长期": choose(quality[0], ORIGIN),
        "四期平均": choose(prior, ORIGIN),
        "邻域中位": inner(prior),
        "事后单点": choose(quality[4], ORIGIN),
        "事后邻域": inner(quality[4]),
    }


def collect(z, i, j, threshold):
    strategy = z.algos[j]
    state = z.labels[i]
    source = z.raw[:, i, j]
    x = source[z.lookup].transpose(2, 0, 1, 3, 4, 5)
    scores, prior = surfaces(x)
    records = []
    for rule, index in selected(scores, prior).items():
        neighbors = all(0 < v < d - 1 for v, d in zip(index, DIMS, strict=True))
        hot, limit, w3, w6 = label(index)
        for y, year in enumerate(z.years):
            base = float(threshold.get(year, np.inf))
            stats = x[(y, *index)]
            n, w, e, d = stats
            info = scores[y]
            values = cube(info, index).ravel() if neighbors else np.array([])
            dd = {}
            if neighbors:
                dd = dict(
                    q25=np.quantile(values, 0.25),
                    q50=np.median(values),
                    q75=np.quantile(values, 0.75),
                    above=int((values > base).sum()),
                )
            records.append(
                dict(
                    state=state,
                    algo=strategy,
                    method=rule,
                    hot=hot,
                    limit=limit,
                    w3=w3,
                    w6=w6,
                    prior=prior[index],
                    begin=year,
                    n=int(n),
                    w=int(w),
                    win=w / n if n else np.nan,
                    equity=e,
                    dd=d,
                    combined=info[index],
                    size=len(values),
                    ahead=bool(info[index] > base),
                    **dd,
                )
            )
    totals = []
    for y in (0, 4, 7, 8):
        year = z.years[y]
        base = float(threshold.get(year, np.inf))
        u = scores[y]
        med = neighborhood(u)
        n, w, e, d = np.moveaxis(x[y], -1, 0)
        totals.append(
            dict(
                state=state,
                algo=strategy,
                begin=year,
                count=u.size,
                empty=int((n == 0).sum()),
                winning=int((u > base).sum()),
                unique_wins=int(
                    (
                        u.reshape(-1, *DIMS[2:])[
                            np.unique(z.lookup.ravel(), return_index=True)[1]
                        ]
                        > base
                    ).sum()
                ),
                plateaus=int((med > base).sum()),
                high=med.max(),
                best=u.max(),
                median=np.median(u),
                win=np.nanmedian(w / np.where(n, n, np.nan)),
                equity=np.median(e),
                drawdown=np.median(d),
                positive=int((e > 1).sum()),
            )
        )
    return records, totals


def run(limit):
    tic = perf_counter()
    z = inputs()
    control = utility.annotate(pd.read_csv(guarded.DIR / "fixed/controls.csv"))
    compare = control.set_index("begin").combined.to_dict()
    points = []
    counts = []
    for i in range(len(z.labels)):
        for j in range(len(z.algos)):
            row, distribution = collect(z, i, j, compare)
            points.extend(row)
            counts.extend(distribution)
        print(i + 1, z.labels[i], round(perf_counter() - tic, 1), flush=True)
        if limit and i + 1 >= limit:
            return
    selected_rows = pd.DataFrame(points)
    allrows = pd.DataFrame(counts)
    require(
        len(selected_rows) == len(z.labels) * len(z.algos) * len(z.years) * 6,
        "漏算迁移",
    )
    table(DIR / "representatives.csv", selected_rows)
    table(DIR / "regions.csv", allrows)
    dump(
        DIR / "audit.json",
        dict(
            observations=len(points),
            regions=len(counts),
            cells=int(np.prod(DIMS)),
            inner=int(np.prod(np.array(DIMS) - 2)),
            shapes=[len(z.keys), len(z.labels), len(z.algos)],
            source=digest(__file__),
            input=digest(js.DIR / "audit.json"),
            files={k: digest(DIR / k) for k in ("regions.csv", "representatives.csv")},
        ),
    )
    print(
        allrows[allrows.begin.eq(2022)]
        .nlargest(8, "high")
        .round(4)
        .to_string(index=False)
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--limit", type=int, default=0)
    opt = cli.parse_args()
    init()
    run(opt.limit)


if __name__ == "__main__":
    main()
