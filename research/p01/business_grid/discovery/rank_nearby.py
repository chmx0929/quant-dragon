"""独立改变名次、比例、观察池、观察时长和切换时间。"""

import argparse
from itertools import product
from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    bank,
    nested,
    period_bank as pb,
    rank_proof as proof,
    rank_records as rec,
    rank_switch as rs,
    smooth,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = rs.DIR.parent / "nearby"
WIDTHS = (480, 420, 450, 460, 470, 490, 500, 510, 540)
FAMILIES = ("SCR", "SC", "CR", "SR", "S", "C", "R", "合并")
CUTS = (25, 5, 10, 15, 20, 22.5, 27.5, 30, 35, 40, 45, 50, 55, 60, 65)
LAGS = (
    (0, 0),
    (1, 0),
    (3, 0),
    (5, 0),
    (10, 0),
    (0, 1),
    (0, 2),
    (0, 3),
    (0, 6),
    (0, 9),
    (0, 12),
)


def counts(values):
    used = (values[:, :, :, :, 0] >= 4).all(axis=0)
    worth = rec.scores(values)
    diff = worth[1] - worth[0]
    wins = np.where(diff > 1e-10, 1.0, np.where(diff < -1e-10, 0.0, 0.5))
    return np.stack(
        [used, used * wins, used & (worth[0] > 0), used & (worth[1] > 0)], axis=-1
    )


def summarize(out, data, days, groups, labels):
    for code, g in zip(labels, groups, strict=True):
        if code == "合并":
            this = data.sum(axis=0, keepdims=True)
        else:
            this = data[g]
        support = this[:, :, :, 0:1]
        divisor = (support > 0).sum(axis=0)
        fractions = (this[:, :, :, 1:] / np.maximum(support, 1)).sum(
            axis=0
        ) / np.maximum(divisor, 1)
        fractions[divisor[:, :, 0] == 0] = np.nan
        series = fractions.reshape(-1, 3)
        axis = pd.DataFrame(
            dict(
                source=code,
                signal=np.repeat(days, len(WIDTHS)),
                width=np.tile(WIDTHS, len(days)),
                observations=support.sum(axis=0).ravel(),
                share=series[:, 0],
                first_good=series[:, 1],
                second_good=series[:, 2],
            )
        )
        out.append(axis)


def collect():
    timer = perf_counter()
    q, old = rec.source(True)
    meta, new = rec.source(False)
    with np.load(nested.read(rec.DIR, "marks.npz")) as f:
        dates = f["signal"]
        ends = f["stops"]
        require(
            np.array_equal(old["days"], f["prior"])
            and np.array_equal(new["days"], f["days"]),
            "时间轴偏移",
        )
    require(q.equals(meta), "方法顺序变化")
    keys = q[["group", "gate"]].to_numpy(np.int32)
    labels = q.kind.to_numpy()
    totals = np.zeros((3, len(ends), len(WIDTHS), 4))
    local = []
    for start in range(0, len(keys), 2048):
        batch = keys[start : start + 2048]
        x = []
        for side in (0, 1):
            a = rec.histories(old, batch, side)
            b = rec.histories(new, batch, side)
            whole = smooth.stitching([a], [b])[0]
            stats = rec.reverse(*whole, ends, np.array(WIDTHS))
            x.append(stats)
            del a, b, whole
        v = counts(np.stack(x))
        for i, k in enumerate("SCR"):
            totals[i] += v[labels[start : start + len(batch)] == k].sum(axis=0)
        local.append(v[:, :, 0].astype(np.float32))
        del x, v, stats
        print(start + len(batch), round(perf_counter() - timer, 1), flush=True)
    raw = np.concatenate(local)
    parts = []
    summarize(
        parts,
        totals,
        dates,
        [[i for i, n in enumerate("SCR") if n in label] for label in FAMILIES],
        FAMILIES,
    )
    out = pd.concat(parts, ignore_index=True)
    test = out[(out.source == "SCR") & (out.width == 480)]
    expected = proof.clock()
    cols = ["share", "first_good", "second_good"]
    require(
        np.allclose(expected[cols], test[cols], rtol=1e-11, atol=1e-11, equal_nan=True),
        "基准观察比例偏差",
    )
    table(DIR / "votes.csv", out)
    np.savez_compressed(
        DIR / "ballots.npz",
        votes=raw,
        groups=labels.astype(str),
        signal=dates,
        names=q.plan.to_numpy(str),
    )
    dump(
        DIR / "audit.json",
        dict(
            widths=WIDTHS,
            methods=len(keys),
            files={p: digest(DIR / p) for p in ("votes.csv", "ballots.npz")},
        ),
    )
    print(len(out), round(perf_counter() - timer, 1), flush=True)


def sample():
    with np.load(nested.read(DIR, "ballots.npz")) as f:
        votes = f["votes"]
        labels = f["groups"]
        signal = f["signal"]
    rows = []
    rng = np.random.default_rng(241216)
    for k in (1, 4, 16, 64, 256, 1024):
        for seed in range(250):
            weighted = []
            for group in "SCR":
                indices = rng.choice(
                    np.flatnonzero(labels == group), size=k, replace=False
                )
                balls = votes[indices].sum(axis=0, dtype=float)
                weighted.append(
                    balls[:, 1:] / np.where(balls[:, :1] > 0, balls[:, :1], np.nan)
                )
            x = np.stack(weighted)
            w = (~np.isnan(x)).sum(axis=0)
            rates = np.nansum(x, axis=0) / np.where(w > 0, w, np.nan)
            rows.append(
                pd.DataFrame(
                    dict(
                        signal=signal,
                        source=f"样本{k}_{seed}",
                        width=480,
                        share=rates[:, 0],
                        first_good=rates[:, 1],
                        second_good=rates[:, 2],
                    )
                )
            )
    return pd.concat(rows, ignore_index=True)


def delayed(days, dates, delay):
    delta, months = delay
    i = np.searchsorted(days, dates)
    require(np.array_equal(days[i], dates), "延迟日期错误")
    return np.searchsorted(i + delta, np.arange(len(days)), side="right") - 1 - months


def observed(records, loc):
    return np.where(loc >= 0, records[np.maximum(loc, 0)], np.nan)


def switches(second, rate):
    x = np.asarray(second)
    return int((x[1:] != x[:-1]).sum()), int((rate[1:] != rate[:-1]).sum())


def layouts(votes, sampled, days):
    labels = []
    sequences = []
    invest = []
    cache = {}
    for (width, source), frame in pd.concat(
        [votes, sampled], ignore_index=True
    ).groupby(["width", "source"], sort=False):
        x = frame[frame.signal.isin(days)]
        dates = x.signal.to_numpy()
        require(dates[0] == days[0] and (dates[1:] > dates[:-1]).all(), "月历错误")
        for delay in LAGS:
            if delay not in cache:
                cache[delay] = delayed(days, dates, delay)
        lab = "缩小样本" if source.startswith("样本") else "设定扰动"
        if lab == "缩小样本":
            combinations = [((0, 0), (0, 0), 50, 25)]
        else:
            combinations = list(
                product([(0, 0)], [(0, 0)], [50, 45, 48, 49, 51, 52, 55], CUTS)
            )
            if width == 480 and source == "SCR":
                combinations += [
                    (a, b, 50, c)
                    for a, b, c in product(LAGS, LAGS, CUTS)
                    if a != (0, 0) or b != (0, 0)
                ]
        for i, j, k, level in combinations:
            ix = cache[i]
            iy = cache[j]
            rank = observed(x.share.to_numpy(), ix) > k / 100 + 1e-12
            # 只延迟比例时允许用当前选定的名次，但不能用未来的历史。
            selected = np.where(
                rank,
                observed(x.second_good.to_numpy(), iy),
                observed(x.first_good.to_numpy(), iy),
            )
            high = selected > level / 100 + 1e-12
            a, b = switches(rank, high)
            labels.append(
                dict(
                    test=lab,
                    source=source,
                    width=width,
                    rank_cut=k,
                    quota_cut=level,
                    rank_days=i[0],
                    quota_days=j[0],
                    rank_months=i[1],
                    quota_months=j[1],
                    rank_changes=a,
                    quota_changes=b,
                    second_days=int(rank.sum()),
                    high_days=int(high.sum()),
                    cutoff="",
                )
            )
            sequences.append(rank)
            invest.append(high)
        if width == 480 and source == "SCR":
            for cutoff in [*dates, "99999999"]:
                base = observed(x.share.to_numpy(), cache[(0, 0)]) > 0.5
                high = days >= cutoff
                a, b = switches(base, high)
                labels.append(
                    dict(
                        test="每个界限",
                        source=source,
                        width=width,
                        rank_cut=50,
                        quota_cut=-1,
                        rank_days=0,
                        quota_days=0,
                        rank_months=0,
                        quota_months=0,
                        rank_changes=a,
                        quota_changes=b,
                        second_days=int(base.sum()),
                        high_days=int(high.sum()),
                        cutoff=cutoff,
                    )
                )
                sequences.append(base)
                invest.append(high)
    return (
        pd.DataFrame(labels).rename_axis("policy").reset_index(),
        np.stack(sequences),
        np.stack(invest),
    )


@njit(parallel=True, cache=True)
def paths(candidates, rank, full, picks, sold, opening, mark, offset, first, stop):
    metrics = np.empty((len(rank) * len(candidates), 4))
    for i in prange(len(metrics)):
        at = i // len(candidates)
        m = i % len(candidates)
        funds = 1.0
        equity = 1.0
        peak = 1.0
        dd = 0.0
        spent = units = 0.0
        held = -1
        due = -1
        previous = -1
        n = w = 0
        for t in range(first, stop):
            j = t - offset
            if previous >= 0 and sold[previous, t - 1] >= 0:
                held = picks[previous, t - 1]
                due = sold[previous, t - 1]
                spent = funds if full[at, j - 1] else 0.5 * funds
                funds -= spent
                units = spent / opening[t, held]
            if due == t:
                cash = units * opening[t, held]
                funds += cash
                w += int(cash > spent * (1 + 1e-12))
                n += 1
                held = due = -1
            previous = -1
            if held >= 0:
                equity = funds + units * mark[t, held]
            else:
                equity = funds
                active = candidates[m, 1 if rank[at, j] else 0, j]
                if active >= 0 and funds > 0 and picks[active, t] >= 0:
                    previous = active
            peak = max(peak, equity)
            dd = max(dd, 1 - equity / peak)
        metrics[i, 0] = n
        metrics[i, 1] = w
        metrics[i, 2] = equity
        metrics[i, 3] = dd
    return metrics


def simulate(early, source, random):
    name = "past" if early else "recent"
    dates, route, offset = rs.dates(early)
    design, ranks, full = layouts(source, random, dates)
    dest = DIR / name
    table(dest / "designs.csv", design)
    np.savez_compressed(
        dest / "masks.npz",
        ranks=np.packbits(ranks, axis=1),
        full=np.packbits(full, axis=1),
        dates=dates,
    )
    refs = pd.read_parquet(
        nested.read(rs.DIR.parent / "exposure" / name, "scores.parquet")
    )
    years = range(2018, 2022) if early else range(2022, 2027)
    frames = []
    with pb.assets(early) as b:
        require(np.array_equal(dates, b.dates[offset:]), "日历变动")
        for year in years:
            start = max(0, b.stamp(str(year) + "0101") - 1)
            results = paths(
                route,
                ranks,
                full,
                b.picks,
                b.sold,
                b.opening,
                b.mark,
                offset,
                start,
                b.size[1],
            )
            frame = pd.DataFrame(results, columns=bank.DAILY)
            frame[["n", "w"]] = frame[["n", "w"]].astype(int)
            frame["win"] = frame.w / frame.n.replace(0, np.nan)
            frame["policy"] = frame.index // len(route)
            frame["id"] = frame.index % len(route)
            frame["begin"] = year
            frame["plan"] = np.array(rs.BASE)[frame.id]
            frame = utility.annotate(frame)
            for index, scheme in [
                (0, 24),
                (CUTS.index(50), 0),
                (design[design.cutoff.eq(dates[0])].policy.iat[0], 9252),
                (design[design.cutoff.eq("99999999")].policy.iat[0], 9240),
            ]:
                target = refs[
                    (refs.begin == year) & (refs.scheme == scheme)
                ].sort_values("id")
                require(
                    np.allclose(
                        frame.loc[frame.policy == index, bank.DAILY],
                        target[bank.DAILY],
                        atol=1e-10,
                        rtol=1e-10,
                    ),
                    "仓位与开关组合不一致",
                )
            frames.append(frame)
            print(year, len(frame), frame.loc[5, "combined"], flush=True)
    table(dest / "scores.parquet", pd.concat(frames, ignore_index=True))
    dump(
        dest / "audit.json",
        dict(
            count=len(design),
            files={
                s: digest(dest / s)
                for s in ("scores.parquet", "designs.csv", "masks.npz")
            },
        ),
    )


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("task", choices=["collect", "simulate"])
    if p.parse_args().task == "collect":
        collect()
    else:
        v = pd.read_csv(nested.read(DIR, "votes.csv"), dtype={"signal": str})
        samples = sample()
        for early in (True, False):
            simulate(early, v, samples)


if __name__ == "__main__":
    main()
