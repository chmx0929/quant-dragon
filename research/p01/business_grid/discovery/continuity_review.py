"""独立重算滚动入选、观察胜负、交易信号，并输出每个源日期和可用买卖说明。"""

import argparse
from unittest.mock import patch
import json

import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    bank,
    basket,
    continuity as ct,
    continuity_variants as cv,
    period_bank as pb,
    pilots,
    rank_slots as slots,
    rolling,
    roster_semantics,
    smooth,
    smooth_review as check,
    utility,
    windows,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = ct.DIR / "review"
SOURCE = cv.DIR / "denial/0"


def chronology(b, order, enabled, settings):
    past = [pb.observations(True, i) for i in (1, 2, 3)]
    now = [pb.observations(False, i) for i in (1, 2, 3)]
    bundle = smooth.stitching(past, now)
    first = past[0][0].shape[1]
    with np.load(pb.ROOT / "2/series.npz") as src:
        dates = np.r_[src["dates"], b.dates]
    series = pd.Series(b.dates)
    changes = [0, *series.groupby(series.str[:6]).tail(1).index[:-1]]
    require(
        len(changes) == 60
        and b.dates[changes[1]] == "20220128"
        and b.dates[changes[-1]] == "20261130",
        "月末日历差异",
    )
    rankings = []
    gates = []
    for key, label in zip(cv.KEYS, cv.NAMES, strict=True):
        cfg = settings.loc[key]
        current = order[cfg.group]
        previous = []
        for ix, t in enumerate(changes):
            end = first + (t + 1 if ix else 0)
            values = np.stack(
                [check.normalized(item, end - 480, end) for item in bundle]
            )
            r = b.book[["setup", "template"]].copy()
            r["expert"] = r.index
            for n, raw in enumerate(values, 1):
                r["case_" + str(n)] = raw
            r["index_score"] = (
                values.min(axis=0) if cfg.basis == "最弱" else values.mean(axis=0)
            )
            r["middle"] = r.groupby("template").index_score.transform("median")
            r["base"] = (1 - cfg.shrink) * r.index_score + cfg.shrink * r.middle
            r["prior"] = r.expert.isin(previous)
            r["score"] = r.base + r.prior.astype(float) * cfg.margin
            rank = (
                r.dropna()
                .sort_values(["score", "expert"], ascending=[False, True])
                .drop_duplicates("setup")
                .head(5)
            )
            previous = rank.expert.head(2).tolist()
            stop = changes[ix + 1] if ix + 1 < len(changes) else len(series)
            require(
                (current[:, t:stop] == np.asarray(previous)[:, None]).all(),
                "滚动名单不符",
            )
            rankings.append(
                rank.assign(
                    algo=label,
                    rank=np.arange(1, len(rank) + 1),
                    first=dates[end - 480],
                    through=dates[end - 1],
                    signal=series.iat[t],
                )
            )
            for d in range(t, stop):
                for place, expert in enumerate(previous):
                    rec = check.gates(bundle[1], cfg.gate, first, expert, d)
                    require(
                        rec["enabled"] == enabled[cfg.gate, expert, d],
                        "近期平仓或停用判定不同",
                    )
                    j = int(b.picks[expert, d])
                    gates.append(
                        dict(
                            algo=label,
                            signal=series.iat[d],
                            slot=place,
                            expert=expert,
                            as_of=dates[first + d - 1],
                            **rec,
                            code=b.a.p.codes[j] if j >= 0 else "",
                            j=j,
                        )
                    )
    return pd.concat(rankings, ignore_index=True), pd.DataFrame(gates)


def read(folder, name):
    q = json.loads((folder / "audit.json").read_bytes())
    require(digest(folder / name) == q["files"][name], "独立复核结果变化")
    if name.endswith(".csv"):
        return pd.read_csv(folder / name)
    return pd.read_parquet(folder / name)


def audit(b):
    conf = ct.layout()[3]
    header = json.loads((ct.DIR / "recent/audit.json").read_bytes())
    f = ct.DIR / "recent/schedule.npz"
    require(digest(f) == header["files"][f.name], "月末变更文件已修改")
    with np.load(f) as src:
        ranking, raw = chronology(b, src["order"], src["enabled"], conf)
    h = read(SOURCE, "daily.parquet")
    o = read(SOURCE, "orders.parquet")
    summary = read(SOURCE, "summary.csv")
    active = o.merge(
        raw[raw.enabled],
        how="left",
        on=["signal", "algo", "slot", "expert", "code", "j"],
        validate="many_to_one",
    )
    require(
        active.enabled.notna().all()
        and (active.as_of < active.signal).all()
        and not active.duplicated(["algo", "begin", "signal", "slot"]).any(),
        "提案与当期规则不符",
    )
    for row in summary.itertuples():
        z = active[(active.algo == row.algo) & (active.begin == row.begin)]
        day = h[(h.algo == row.algo) & (h.begin == row.begin)]
        cash = conf.loc[cv.KEYS[cv.NAMES.index(row.algo)], "first"]
        require(
            np.allclose(
                day.nav,
                day.slot_0 * cash + day.slot_1 * (1 - cash),
                rtol=1e-11,
                atol=1e-11,
            ),
            "双仓复利不符",
        )
        done = z[z.exit.ne("")]
        require(
            row.n == len(done)
            and row.w == done.net.gt(0).sum()
            and np.isclose(row.equity, day.nav.iat[-1])
            and np.isclose(row.dd, 1.0 - (day.nav / day.nav.cummax()).min()),
            "汇总与成交不同",
        )
    for name, frame in (
        ("rankings.csv", ranking),
        ("signals.parquet", raw),
        ("orders.parquet", active),
        ("daily.parquet", h),
        ("comparison.csv", summary),
        ("templates.csv", pilots.attributes(b)),
    ):
        table(DIR / name, frame)
    proof = pilots.check_proofs(b.a, active, DIR)
    report = dict(
        unique=len(proof),
        direct=int(proof.verified.sum()),
        decisions=len(o),
        logs=len(raw),
        ranks=len(ranking),
        files={
            name: digest(DIR / name)
            for name in (
                "rankings.csv",
                "signals.parquet",
                "orders.parquet",
                "daily.parquet",
                "templates.csv",
                "comparison.csv",
                "proof.parquet",
                "ledger.csv",
            )
        },
    )
    dump(DIR / "audit.json", report)
    print({k: v for k, v in report.items() if k != "files"}, flush=True)


@njit(cache=True, parallel=True)
def starts(orders, enabled, picks, sold, opening, mark, spans, weight):
    last = picks.shape[1]
    result = np.full((last - 1, len(spans) + 1, 4), np.nan)
    for start in prange(last - 1):
        held, n, w = ct.two(
            orders, enabled, picks, sold, opening, mark, start, last, False
        )
        history = weight * held[0] + (1.0 - weight) * held[1]
        for i in range(len(spans) + 1):
            end = last - start if i == len(spans) else spans[i] + 1
            if end > last - start:
                continue
            (
                result[start, i, 0],
                result[start, i, 1],
                result[start, i, 2],
                result[start, i, 3],
            ) = rolling.stats(history, n, w, 0, end)
    return result


def episodes(b):
    path = ct.DIR / "windows"
    conf = ct.layout()[3]
    original = read(windows.DIR, "accounts.parquet")
    control = original[original.algo == "online"]
    panels = [control]
    topics = basket.contexts(b)
    standard = slots.designs().iloc[0]
    ref = read(DIR, "comparison.csv")
    checked = []
    with np.load(ct.DIR / "recent/schedule.npz") as src:
        orders = src["order"]
        flags = src["enabled"]
    for key, label in zip(cv.KEYS, cv.NAMES, strict=True):
        row = conf.loc[key]
        weight = row["first"]
        order = orders[row.group]
        enabled = flags[row.gate]
        data = starts(
            order,
            enabled,
            b.picks,
            b.sold,
            b.opening,
            b.mark,
            np.asarray(windows.SPANS),
            weight,
        )
        for j, start in enumerate(range(0, len(b.dates) - 60, 83)):
            width = windows.SPANS[j % len(windows.SPANS)]
            stop = min(len(b.dates), start + width + 1)
            h, _ = slots.verify(b, order, enabled, topics, standard, start, stop)
            path0 = h.slot_0 * weight + h.slot_1 * (1.0 - weight)
            x = rolling.stats(
                path0.to_numpy(), h.n.to_numpy(), h.w.to_numpy(), 0, len(h)
            )
            index = windows.SPANS.index(width) if stop - start == width + 1 else -1
            require(
                np.allclose(x, data[start, index], atol=1e-10, rtol=1e-10),
                "空仓重启不符",
            )
            checked.append(
                dict(algo=label, first=b.dates[start], last=b.dates[stop - 1])
            )
        for r in ref[ref.algo.eq(label)].itertuples():
            start = max(0, b.stamp(str(r.begin) + "0101") - 1)
            require(
                np.allclose(
                    data[start, -1], [r.n, r.w, r.equity, r.dd], rtol=1e-10, atol=1e-10
                ),
                "年度重启变更",
            )
        i, j = np.where(np.isfinite(data[:, :, 0]))
        span = np.asarray([*windows.SPANS, 0])[j]
        end = np.where(span == 0, len(b.dates) - 1, i + span)
        z = pd.DataFrame(data[i, j], columns=bank.DAILY)
        z["win"] = z.w / z.n.replace(0, np.nan)
        z[["n", "w"]] = z[["n", "w"]].astype(int)
        z = utility.annotate(z)
        z["combined"] = z.combined.mask(z.n.eq(0))
        z = z.assign(
            algo=label,
            signal=b.dates[i],
            first=b.dates[i + 1],
            last=b.dates[end],
            span=span,
        )
        if label == "s510":
            prior = original[original.algo.eq(label)].reset_index(drop=True)
            require(
                np.allclose(prior[bank.DAILY], z[bank.DAILY], rtol=1e-10, atol=1e-10),
                "月度对照重启变化",
            )
        panels.append(z)
    q = pd.concat(panels, ignore_index=True)
    table(path / "accounts.parquet", q)
    table(path / "comparison.csv", windows.compare(q))
    table(path / "checks.csv", pd.DataFrame(checked))
    dump(
        path / "audit.json",
        dict(
            paths=len(q),
            rechecks=len(checked),
            files={
                k: digest(path / k)
                for k in ("accounts.parquet", "checks.csv", "comparison.csv")
            },
        ),
    )
    print(len(q), len(checked), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("mode", choices=("audit", "review", "windows"))
    opts = cli.parse_args()
    init()
    if opts.mode == "review":
        with patch.object(roster_semantics.roster_audit, "outpath", lambda _: DIR):
            roster_semantics.review("continuity")
        return
    with pb.assets(False) as b:
        if opts.mode == "audit":
            audit(b)
        else:
            episodes(b)


if __name__ == "__main__":
    main()
