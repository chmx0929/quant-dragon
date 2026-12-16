"""在同月配对抽样中重算三项指标，记录整个参数族同时比较产生的最大偏差。"""

from hashlib import sha256
import argparse
import json
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    bank,
    basket,
    guarded,
    multiplicity as mp,
    period_bank as pb,
    rank_slots as slots,
    reliability as rel,
    smooth,
    smooth_review,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = guarded.DIR / "uncertainty"
MEASURES = ("equity", "win", "dd", "combined", "n")
YEARS = (2022, 2023, 2024, 2025, 2026)
SPANS = (1, 3, 6)
SEED = 2026121602


@njit(cache=True, parallel=True)
def curves(plans, cfg, order, enabled, topics, picks, sold, opening, mark, first, stop):
    m = len(plans) * len(cfg)
    nav = np.empty((m, stop - first), np.float64)
    closed = np.empty_like(nav, dtype=np.int16)
    wins = np.empty_like(closed)
    for j in prange(len(plans)):
        group, gate = plans[j]
        ranks, selected, days, keys = slots.views(
            order[group], enabled[gate], picks, sold, topics
        )
        for k in range(len(cfg)):
            seats, width, style, themes = cfg[k]
            y, n, w, _ = basket.simulate(
                ranks[:, :width],
                ranks[0],
                seats,
                style,
                bool(themes),
                selected,
                keys,
                days,
                opening,
                mark,
                first,
                stop,
            )
            g = j * len(cfg) + k
            nav[g] = y
            closed[g] = n
            wins[g] = w
    return nav, closed, wins


def files():
    root = smooth.directory(False)
    audit = json.loads((root / "audit.json").read_bytes())
    for file in ("layout.csv", "scores.parquet", "schedule.npz"):
        require(digest(root / file) == audit["files"][file], "名单文件变化")
    pairs, variants, settings, ids = smooth.layout()
    require(settings.equals(pd.read_csv(root / "layout.csv")), "参数族变化")
    with np.load(root / "schedule.npz") as f:
        order = f["order"]
        active = f["enabled"]
        dates = f["days"]
    return (
        pairs[["group", "gate"]].to_numpy(np.int32),
        variants[["seats", "width", "kind", "themes"]].to_numpy(np.int32),
        settings,
        ids,
        order,
        active,
        dates,
        pd.read_parquet(root / "scores.parquet"),
    )


def original(year, ids):
    base = guarded.DIR / "fixed"
    h = pd.read_parquet(base / "accounts.parquet")
    o = pd.read_parquet(base / "orders.parquet")
    h = h.loc[h.begin == year]
    o = o.loc[o.begin == year]
    nav, closed, wins = mp.basic(h, o)
    current = pd.read_parquet(smooth_review.DIR / "daily.parquet")
    data = [(nav[0], closed[0], wins[0])]
    for i in ids:
        group = current[(current.id == i) & (current.begin == year)]
        require(np.array_equal(h.day, group.day), "抽样未对齐")
        data.append(tuple(group[k].to_numpy() for k in ("nav", "n", "w")))
    full = tuple(np.stack(item) for item in zip(*data, strict=True))
    cut = int(str(h.day.iloc[0])[:4] < str(year))
    if cut:
        require(
            (full[0][:, 0] == 1.0).all() and (full[1][:, 0] == 0).all(), "首日未空仓"
        )
    trimmed = tuple(np.ascontiguousarray(a[:, cut:]) for a in full)
    calendar = h.iloc[cut:].reset_index(drop=True)
    return calendar, trimmed, cut


def returns(data):
    nav, n, w = data
    require((nav > 0).all() and (n >= w).all(), "观察值错误")
    return np.stack(
        [
            nav / np.column_stack([np.ones(len(nav)), nav[:, :-1]]),
            np.diff(n, axis=1, prepend=0),
            np.diff(w, axis=1, prepend=0),
        ],
        axis=2,
    )


def paired(year, span, plan, data, ids, guide):
    raw = rel.block_paths(returns(data), plan.raw)
    ref = bank.summarize(data)
    raw[raw[:, :, 4] == 0] = np.nan
    require(
        np.allclose(raw[0, :, 3], guide, equal_nan=True, atol=1e-9, rtol=1e-10),
        "基准配对抽样变化",
    )
    observed = ref[list(MEASURES)].to_numpy()
    records = []
    for i, key in enumerate(ids, start=1):
        for j, label in enumerate(MEASURES[:4]):
            delta = raw[i, :, j] - raw[0, :, j]
            delta = delta[np.isfinite(delta)]
            p = np.quantile(delta, [0.025, 0.05, 0.25, 0.5, 0.75, 0.95, 0.975])
            sign = -1.0 if j == 2 else 1.0
            records.append(
                dict(
                    begin=year,
                    months=span,
                    id=key,
                    metric=label,
                    online=observed[0, j],
                    actual=observed[i, j],
                    gap=observed[i, j] - observed[0, j],
                    better=(delta * sign > 1e-10).mean(),
                    tie=(np.abs(delta) <= 1e-10).mean(),
                    q025=p[0],
                    q05=p[1],
                    q25=p[2],
                    median=p[3],
                    q75=p[4],
                    q95=p[5],
                    q975=p[6],
                    valid=len(delta),
                )
            )
    return pd.DataFrame(records), raw


class Correction:
    def __init__(self, year, span, rounds, calendar, data, ids):
        self.year, self.span = year, span
        self.plan = mp.chunks(calendar, rounds, span, SEED + year * 10 + span)
        self.base = bank.summarize(data).iloc[0].combined
        stats = mp.aggregate(*data, self.plan.ranges, self.plan.draws)
        mp.check(data, self.plan, stats)
        self.guide = stats[0]
        self.summary, self.sample = paired(year, span, self.plan, data, ids, self.guide)
        self.upper = np.full(rounds, -np.inf)
        self.lower = np.full(rounds, -np.inf)
        self.high = np.full(rounds, -np.inf)
        self.total = 0

    def add(self, data, original):
        trial = mp.aggregate(*data, self.plan.ranges, self.plan.draws)
        if self.total == 0:
            mp.check(data, self.plan, trial)
        self.total += len(trial)
        gap = trial - self.guide
        observed = original - self.base
        residual = gap - observed[:, None]
        self.upper = np.fmax(self.upper, np.nanmax(residual, axis=0))
        self.lower = np.fmax(self.lower, np.nanmax(-residual, axis=0))
        self.high = np.fmax(self.high, np.nanmax(gap, axis=0))

    def finish(self, dest, total):
        valid = np.isfinite(self.upper) & np.isfinite(self.lower)
        top, bottom = self.upper[valid], self.lower[valid]
        mask = self.summary.metric.eq("combined")
        x = self.summary.loc[mask].copy()
        x["unique"] = self.total
        x["nominal"] = total
        x["upper95"] = np.quantile(top, 0.95)
        x["lower95"] = np.quantile(bottom, 0.95)
        x["lower_bound"] = x.gap - x.upper95
        x["upper_bound"] = x.gap + x.lower95
        x["adjusted_tail"] = [(1 + (top >= g).sum()) / (1 + len(top)) for g in x.gap]
        x["best_original"] = float(self.best - self.base)
        x["best_lower"] = x.best_original - x.upper95
        np.savez_compressed(
            dest / f"samples_{self.span}.npz",
            raw=self.sample,
            upper=self.upper,
            lower=self.lower,
            best=self.high,
        )
        return x


def fingerprint(arr, i):
    key = sha256()
    for x in arr:
        key.update(np.ascontiguousarray(x[i]).view(np.uint8))
    return key.digest()


def run(b, params, dest, year, rounds, limit):
    tic = perf_counter()
    output = dest / str(year)
    output.mkdir(exist_ok=True, parents=True)
    pairs, variants, settings, ids, order, active, dates, history = params
    calendar, baseline, cut = original(year, ids)
    begin = max(0, b.stamp(str(year) + "0101") - 1)
    require(np.array_equal(dates[begin + cut :], calendar.day), "起点错位")
    original_scores = (
        history[history.begin == year].sort_values("id").reset_index(drop=True)
    )
    topics = basket.contexts(b)
    corrections = [
        Correction(year, span, rounds, calendar, baseline, ids) for span in SPANS
    ]
    table(
        output / "paired.csv",
        pd.concat([v.summary for v in corrections], ignore_index=True),
    )
    print("paired", year, round(perf_counter() - tic, 1), flush=True)
    seen = {}
    records = []
    count = 0
    width = 96
    for at in range(0, len(pairs), width):
        if limit and at >= limit:
            break
        data = curves(
            pairs[at : at + width],
            variants,
            order,
            active,
            topics,
            b.picks,
            b.sold,
            b.opening,
            b.mark,
            begin,
            b.size[1],
        )
        data = tuple(np.ascontiguousarray(x[:, cut:]) for x in data)
        stats = bank.summarize(data)
        index = np.arange(at * len(variants), at * len(variants) + len(stats))
        columns = [*bank.DAILY, "combined"]
        require(
            np.allclose(
                original_scores.loc[index, columns],
                stats[columns],
                rtol=1e-10,
                atol=1e-10,
            ),
            "重演结果变化",
        )
        selected = []
        for i, idx in enumerate(index):
            key = fingerprint(data, i)
            if key not in seen and stats.n.iat[i] > 0 and stats.equity.iat[i] > 0:
                seen[key] = int(idx)
                selected.append(i)
            records.append((idx, seen.get(key, -1), stats.combined.iat[i]))
            if idx in ids:
                for x, y in zip(data, baseline, strict=True):
                    require(
                        np.allclose(
                            x[i], y[1 + ids.index(idx)], rtol=1e-11, atol=1e-11
                        ),
                        "主方案独立对账不一致",
                    )
        count += len(stats)
        if selected:
            raw = tuple(x[selected] for x in data)
            score = stats.combined.to_numpy()[selected]
            for trial in corrections:
                trial.add(raw, score)
        if at % (width * 10) == 0:
            print(year, count, len(seen), round(perf_counter() - tic, 1), flush=True)
    require(limit or count == len(settings) == len(original_scores), "参数数量不一致")
    results = pd.DataFrame(records, columns=["id", "representative", "combined"])
    table(output / "tested.parquet", results)
    for trial in corrections:
        trial.best = results.combined.max()
        require(trial.total == len(seen), "去重数量不一致")
    frame = pd.concat(
        [trial.finish(output, count) for trial in corrections], ignore_index=True
    )
    table(output / "multiple.csv", frame)
    dump(
        output / "audit.json",
        dict(
            full=not limit,
            rounds=rounds,
            scheduled=count,
            distinct=len(seen),
            seed=SEED,
            files={
                f.name: digest(f)
                for f in output.iterdir()
                if f.suffix in (".npz", ".csv", ".parquet")
            },
        ),
    )
    print("done", year, count, len(seen), round(perf_counter() - tic, 2), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--rounds", type=int, default=10000)
    cli.add_argument("--years", type=int, nargs="+", default=YEARS)
    cli.add_argument("--limit", type=int, default=0)
    args = cli.parse_args()
    init()
    params = files()
    dest = DIR / "smoke" if args.limit else DIR
    with pb.assets(False) as b:
        for year in args.years:
            run(b, params, dest, year, args.rounds, args.limit)


if __name__ == "__main__":
    main()
