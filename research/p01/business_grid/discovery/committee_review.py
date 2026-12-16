"""从历史评分重建入围票池，独立核对实际名次、票数与综合指标。"""

import argparse
import json
from unittest.mock import patch
import numpy as np
import pandas as pd
from . import (
    basket,
    committee as cm,
    continuity as ct,
    nested,
    period_bank as pb,
    pilots,
    roster_semantics,
)
from .common import init, digest, dump, table
from ..settings import require

DIR = cm.DIR / "review"
KEYS = (7203, 11424, 5889, 7200, 0)
NAMES = tuple("v" + str(i) for i in KEYS)


def read(file, check):
    v = cm.DIR / file
    require(
        digest(v) == json.loads((cm.DIR / check).read_bytes())["files"][file],
        "来源改变",
    )
    return v


def params():
    with np.load(read("schedule.npz", "vote.json")) as z:
        order, days = z["order"], z["days"]
    return (
        pd.read_csv(read("layout.csv", "comparison.json")),
        order,
        days,
        pd.read_parquet(read("scores.parquet", "comparison.json")),
    )


def slots_by_day(dates, interval):
    # 截止日若在月中，不能借最后一天进入新月份。
    stamps = pd.DatetimeIndex(pd.to_datetime(dates, format="%Y%m%d"))
    monthly = np.r_[0, np.flatnonzero(stamps.month[1:] != stamps.month[:-1])]
    periods = np.zeros(len(dates), np.int32)
    for j, point in enumerate(monthly[1:], start=1):
        if interval == "冻结":
            break
        if interval == "每年" and stamps.year[point] == stamps.year[point + 1]:
            continue
        periods[point:] = j
    return monthly, periods


def independent_cut(settings, grades, method, percent, families):
    groups = []
    for label in families:
        y = grades[:, cm.MEASURES.index(method)]
        valid = (settings.kind.to_numpy() == label) & np.isfinite(y)
        scores = pd.Series(y[valid], index=np.flatnonzero(valid))
        limit = max(1, int(np.ceil(len(scores) * percent / 100)))
        ranked = scores.nlargest(limit, keep="all")
        require(len(ranked) > 0, "无可用提名")
        groups.append(ranked.index.to_numpy())
    return groups


def selection(d, leaders, orders, flags, method, minimum, setup):
    width = len(setup)
    total = np.prod([len(items) for items in leaders], dtype=np.int64)
    raw = np.zeros(width, np.int64)
    active = np.zeros(width, np.int64)
    first = np.zeros(width, np.int64)
    for names in leaders:
        rows = orders[names[:, 0], :, d]
        weight = total // len(names)
        gates = flags[names[:, 1, None], rows, d] & (rows >= 0)
        raw += weight * np.bincount(rows[rows >= 0], minlength=width)
        active += weight * np.bincount(rows[gates], minlength=width)
        first += weight * np.bincount(rows[:, 0][gates[:, 0]], minlength=width)
    require(method in ("开启才投", "跟随多数"), "未支持的投票口径")
    scores = active if method == "开启才投" else raw
    ranking = np.argsort(-scores, kind="stable")
    ranked = ranking[scores[ranking] > 0]
    result = [-1, -1]
    log = []
    denom = total * len(leaders)
    if not len(ranked):
        return result, log
    rest = ranked[setup[ranked] != setup[ranked[0]]]
    for k, allowed in enumerate((ranked, rest)):
        if not len(allowed):
            continue
        j = allowed[0]
        ties = allowed[scores[allowed] == scores[j]]
        if scores[j] * 100 >= minimum * denom and (
            method == "开启才投" or 2 * active[j] > raw[j]
        ):
            result[k] = int(j)
        log.append(
            dict(
                slot=k,
                expert=int(j),
                vote=scores[j] / denom,
                passed=result[k] >= 0,
                first_vote=first[j] / denom,
                unrestricted=raw[j] / denom,
                approved=active[j] / denom,
                count=len(ties),
                tied_rules=",".join(map(str, ties)),
            )
        )
    return result, log


def chronology(settings, orders, flags, dates, setup, meta, expected):
    with np.load(nested.read(cm.DIR, "ratings.npz")) as z:
        ratings = z["ratings"]
        pts = z["points"]
        cutoff = z["observed"]
    records = []
    elections = []
    ids = settings[["group", "gate"]].to_numpy(int)
    for key, name in zip(KEYS, NAMES, strict=True):
        row = meta.loc[key]
        intervals, idx = slots_by_day(dates, row.interval)
        require(np.array_equal(pts, intervals), "换月记录不符")
        for m in np.unique(idx):
            selected = independent_cut(
                settings, ratings[m], row.measure, row.fraction, row.bloc
            )
            base = dates[intervals[m]]
            require(cutoff[m] == (base if m else "20211231"), "调整日读取范围错误")
            for data in selected:
                elections.append(
                    settings.iloc[data].assign(
                        algo=name,
                        signal=base,
                        observed=cutoff[m],
                        grade=ratings[m, data, cm.MEASURES.index(row.measure)],
                    )
                )
            leaders = [ids[x] for x in selected]
            for d in np.flatnonzero(idx == m):
                result, log = selection(
                    d, leaders, orders, flags, row.method, row.minimum, setup
                )
                require(
                    np.array_equal(result, expected[row.group, :, d]),
                    "逐日票数不符 " + name + " " + dates[d],
                )
                records.extend(
                    dict(
                        algo=name,
                        signal=dates[d],
                        as_of=dates[d - 1] if d else "20211231",
                        election=base,
                        **v,
                    )
                    for v in log
                )
        print(name, len(records), flush=True)
    return pd.DataFrame(records), pd.concat(elections, ignore_index=True)


def audit(b):
    meta, expected, days, stats = params()
    rules, orders, flags, dates, _ = cm.sources(False)
    require(
        np.array_equal(dates, b.dates) and np.array_equal(days, dates), "时间轴漂移"
    )
    votes, models = chronology(
        rules, orders, flags, dates, pd.factorize(b.book.setup)[0], meta, expected
    )
    yes = votes[votes.passed]
    topics = basket.contexts(b)
    enabled = np.ones((1, *b.picks.shape), bool)
    summaries = []
    daily = []
    trades = []
    for key, label in zip(KEYS, NAMES, strict=True):
        for year in range(2022, 2027):
            start = max(0, b.stamp(str(year) + "0101") - 1)
            saved = stats[(stats.id == key) & (stats.begin == year)]
            require(len(saved) == 1, "统计漏行")
            h, o = ct.verify(
                b, expected, enabled, topics, saved.iloc[0], start, len(dates)
            )
            n = len(o[o.exit.ne("")])
            z = saved.iloc[0]
            require(
                n == z.n
                and int(o.net.gt(0).sum()) == z.w
                and np.isclose(z.equity, h.nav.iloc[-1])
                and np.isclose(z.dd, 1 - (h.nav / h.nav.cummax()).min()),
                "复利或交易计数不同",
            )
            summaries.append(saved.assign(algo=label))
            daily.append(h.assign(algo=label, begin=year))
            trades.append(o.assign(algo=label, begin=year))
    valid = pd.concat(trades, ignore_index=True).merge(
        yes, on=["algo", "signal", "slot", "expert"], how="left", validate="many_to_one"
    )
    require(
        valid["vote"].notna().all() and (valid.as_of < valid.signal).all(),
        "入选名次没有通过表决",
    )
    for name, x in (
        ("comparison.csv", pd.concat(summaries, ignore_index=True)),
        ("daily.parquet", pd.concat(daily, ignore_index=True)),
        ("orders.parquet", valid),
        ("votes.csv", votes),
        ("models.parquet", models),
        ("templates.csv", pilots.attributes(b)),
    ):
        table(DIR / name, x)
    proof = pilots.check_proofs(b.a, valid, DIR)
    names = (
        "comparison.csv",
        "daily.parquet",
        "orders.parquet",
        "votes.csv",
        "models.parquet",
        "templates.csv",
        "ledger.csv",
        "proof.parquet",
    )
    dump(
        DIR / "audit.json",
        dict(
            unique=len(proof),
            direct=int(proof.verified.sum()),
            votes=len(votes),
            decisions=len(valid),
            files={name: digest(DIR / name) for name in names},
        ),
    )
    print("confirmed", len(valid), len(proof), int(proof.verified.sum()), flush=True)


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("task", choices=("audit", "review"))
    if p.parse_args().task == "review":
        with patch.object(roster_semantics.roster_audit, "outpath", lambda _: DIR):
            roster_semantics.review("committee")
    else:
        with pb.assets(False) as b:
            audit(b)


if __name__ == "__main__":
    main()
