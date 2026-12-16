"""隔离小编号打破平局的贡献。随机号在每日知道价格前生成，不用事后盈亏识别。"""

from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    bank,
    basket,
    committee as cm,
    committee_review as cr,
    continuity as ct,
    guarded,
    period_bank as pb,
    smooth,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = cm.DIR / "ties"
SEED = 202612160332
DRAWS = 10000
FIXED = (
    "原始",
    "反向",
    "无并列",
    "只取并列",
    "过去240日",
    "过去480日",
    "过去960日",
    "平均",
    "最弱",
)
RANDOM = ("固定重排", "每年重排", "逐日重排")


def ties(days):
    table0 = pd.read_csv(cr.DIR / "votes.csv", dtype={"signal": str, "tied_rules": str})
    require(
        table0[table0.algo.isin(["v5889", "v11424", "v0"])]["count"].eq(1).all(),
        "对照也有并列",
    )
    votes = table0[(table0.algo == "v7203") & table0.slot.eq(0) & table0.passed]
    values = np.full((len(days), int(votes["count"].max())), -1, np.int16)
    for x in votes.itertuples():
        row = [int(i) for i in x.tied_rules.split(",")]
        require(min(row) == x.expert and len(row) == x.count, "并列清单错误")
        values[days.searchsorted(x.signal), : len(row)] = row
    require(((values >= 0).sum(axis=1) > 1).sum() == 605, "并列数量变化")
    return values


def alternatives(values, history, offset):
    arr = np.full((len(FIXED), len(values)), -1, np.int16)
    for t, row in enumerate(values):
        x = row[row >= 0]
        if len(x) == 0:
            continue
        arr[0, t] = x[0]
        arr[1, t] = x[-1]
        if len(x) == 1:
            arr[2, t] = x[0]
            arr[4:, t] = x[0]
            continue
        arr[3, t] = x[0]
        end = offset + t
        frame = []
        for length in (240, 480, 960):
            start = end - length
            curves, count, wins = [a[x, start - 1 : end] for a in history]
            v = curves[:, -1] / curves[:, 0]
            dd = 1 - (curves / np.maximum.accumulate(curves, axis=1)).min(axis=1)
            n = count[:, -1] - count[:, 0]
            w = wins[:, -1] - wins[:, 0]
            grade = np.log2(v) + 10 * (w - 0.5 * n) / (n + 20) - 10 * dd
            frame.append(np.where(n > 0, grade, np.nan))
        for j, s in enumerate([*frame, np.mean(frame, axis=0), np.min(frame, axis=0)]):
            if np.isfinite(s).any():
                arr[j + 4, t] = x[np.nanargmax(np.round(s, 10))]
    return arr


def simulated(values, years, width, draws, seed, mode):
    rng = np.random.default_rng(seed)
    use = np.flatnonzero(values[:, 1] >= 0)
    paths = np.broadcast_to(values[:, 0], (draws, len(values))).copy()
    idx = values[use]
    count = (idx >= 0).sum(axis=1)
    if mode == "逐日重排":
        chosen = (rng.random((draws, len(use))) * count).astype(int)
        paths[:, use] = idx[np.arange(len(use)), chosen]
    else:
        for group in [0] if mode == "固定重排" else np.unique(years):
            active = np.ones(len(use), bool) if group == 0 else years[use] == group
            names = idx[active]
            for i in range(0, draws, 500):
                current = paths[i : i + 500]
                scores = rng.permuted(
                    np.broadcast_to(
                        np.arange(width, dtype=np.int16), (len(current), width)
                    ),
                    axis=1,
                )
                ranked = np.where(names >= 0, scores[:, names], width)
                selected = np.argmin(ranked, axis=2)
                current[:, use[active]] = names[np.arange(len(names)), selected]
    return paths


@njit(cache=True, parallel=True)
def scores(paths, picks, sold, opens, mark, first, last):
    result = np.empty((len(paths), 4))
    for i in prange(len(paths)):
        data = bank.shadow(paths[i], picks, sold, opens, mark, first, last)
        peak = 1.0
        dd = 0.0
        n = 0
        for j in range(len(data)):
            peak = max(peak, data[j, 0])
            dd = max(dd, 1.0 - data[j, 0] / peak)
            n += int(data[j, 3])
        result[i, 0] = n
        result[i, 1] = data[-1, 5]
        result[i, 2] = data[-1, 0]
        result[i, 3] = dd
    return result


def summarize(data):
    online = pd.read_csv(guarded.DIR / "fixed/controls.csv")
    standard = utility.annotate(online[online.algo.eq("online")]).set_index("begin")
    result = []
    for (method, y), z in data.groupby(["method", "begin"]):
        baseline = standard.loc[y]
        original = data[data.method.eq("原始") & data.begin.eq(y)].iloc[0]
        values = dict(method=method, begin=y, size=len(z))
        for col in ("combined", "win", "equity", "dd"):
            k = -1 if col == "dd" else 1
            q = z[col].quantile([0.05, 0.5, 0.95])
            values.update(
                {
                    col + "_p05": q.iloc[0],
                    col + "_median": q.iloc[1],
                    col + "_p95": q.iloc[2],
                    col + "_better": ((z[col] - baseline[col]) * k > 1.0e-10).mean(),
                    col + "_original": (
                        (z[col] - original[col]) * k >= -1.0e-10
                    ).mean(),
                }
            )
        result.append(values)
    return pd.DataFrame(result)


def main():
    init()
    tic = perf_counter()
    hist = smooth.stitching([pb.observations(True, 2)], [pb.observations(False, 2)])[0]
    meta, order, days, stats = cr.params()
    values = ties(days)
    offset = len(hist[0][0]) - len(days)
    fixed = alternatives(values, hist, offset)
    require(np.array_equal(fixed[0], order[meta.loc[7203, "group"], 0]), "基准提案不符")
    years = np.array([int(d[:4]) for d in days])
    methods = [*FIXED, *np.repeat(RANDOM, DRAWS)]
    paths = np.vstack(
        [
            fixed,
            *[
                simulated(values, years, len(hist[0]), DRAWS, SEED + j, name)
                for j, name in enumerate(RANDOM)
            ],
        ]
    )
    require(
        np.all(
            (paths < 0)
            | (paths == values[:, 0])
            | (paths == values[:, 1])
            | (paths == values[:, 2])
            | (paths == values[:, 3])
        ),
        "非并列获选",
    )
    detail = []
    charts = []
    tickets = []
    with pb.assets(False) as b:
        earlier = np.ones((1, *b.picks.shape), bool)
        topics = basket.contexts(b)
        for year in range(2022, 2027):
            start = max(0, b.stamp(str(year) + "0101") - 1)
            raw = scores(paths, b.picks, b.sold, b.opening, b.mark, start, len(days))
            control = stats[(stats.id == 7203) & (stats.begin == year)].iloc[0]
            require(
                np.allclose(
                    raw[0], control[bank.DAILY].to_numpy(float), rtol=1e-10, atol=1e-10
                ),
                "单仓未复原",
            )
            f = pd.DataFrame(raw, columns=bank.DAILY)
            f[["n", "w"]] = f[["n", "w"]].astype(int)
            f["win"] = f.w / f.n.replace(0, np.nan)
            frame = utility.annotate(f).assign(
                method=methods,
                begin=year,
                sample=np.arange(len(f)),
                group=np.arange(len(f)),
                first=1.0,
                gate=0,
            )
            detail.append(frame)
            for j in np.r_[
                np.arange(len(FIXED)),
                len(FIXED) + DRAWS * np.arange(3),
                np.random.default_rng(year).integers(len(f), size=6),
            ]:
                z = frame.iloc[j].copy()
                z["group"] = 0
                h, o = ct.verify(
                    b,
                    np.repeat(paths[None, j : j + 1], 2, axis=1),
                    earlier,
                    topics,
                    z,
                    start,
                    len(days),
                )
                charts.append(h.assign(method=methods[j], begin=year, sample=j))
                if len(o):
                    tickets.append(o.assign(method=methods[j], begin=year, sample=j))
            print(year, len(raw), round(perf_counter() - tic, 1), flush=True)
    data = pd.concat(detail, ignore_index=True)
    table(DIR / "simulations.parquet", data)
    table(DIR / "summary.csv", summarize(data))
    table(DIR / "daily.parquet", pd.concat(charts, ignore_index=True))
    table(DIR / "orders.parquet", pd.concat(tickets, ignore_index=True))
    np.savez_compressed(DIR / "entries.npz", fixed=fixed, days=days, candidates=values)
    dump(
        DIR / "audit.json",
        dict(
            seed=SEED,
            draws=DRAWS,
            checks=len(charts),
            files={
                n: digest(DIR / n)
                for n in (
                    "entries.npz",
                    "daily.parquet",
                    "orders.parquet",
                    "summary.csv",
                    "simulations.parquet",
                )
            },
        ),
    )


if __name__ == "__main__":
    main()
