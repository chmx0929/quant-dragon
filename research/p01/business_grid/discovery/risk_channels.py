"""区分实际可交易股票、观察价格、名次切换的影响。"""

import argparse
from time import perf_counter
from unittest.mock import patch
import numpy as np
import pandas as pd
from . import (
    bank,
    issue_runner as run,
    nested,
    rank_records as rec,
    relearn as rl,
    rank_changes as rc,
    rank_train as tr,
)
from .common import digest, dump, init, table
from ..settings import require

DIR = rl.DIR / "risk_channels"
VOTES = (
    "原观察",
    "扩展观察",
    "等权",
    "分歧维持原名次",
    "分歧按平均分差",
    "分歧按中位分差",
    "分歧第一名",
    "分歧第二名",
)


def reconstruct(root, i, left, right):
    traces = []
    src = root / str(i)
    p = run.load(src / "past", left)
    r = run.load(src / "recent", right)
    groups = rl.policies()
    original = rl.precise

    def margin(values, kinds):
        row = original(values, kinds)
        use = np.min(values[:, :, 0], axis=0) >= 4
        grades = rec.scores(values)
        gap = grades[1] - grades[0]
        results = [gap[use & (kinds == k)] for k in "SCR"]
        scores = [(np.mean(a), np.median(a)) for a in results if len(a)]
        mean, median = np.mean(scores, axis=0) if scores else (np.nan, np.nan)
        return dict(**row, average=mean, median=median)

    for a, b in ((p, None), (r, p)):
        order, flags = rl.schedule(a, b)
        steps = max(0, int(a.days.searchsorted("20180101")) - 1)
        traces.append((a, order, flags, steps))
    with patch.object(rl, "precise", margin):
        vote = rl.polls(groups, traces)
    old = pd.read_csv(
        nested.read(src / "paths", "polls.csv"),
        dtype={"update": str, "through": str},
        keep_default_na=False,
    )
    require(
        np.array_equal(vote["update"], old["update"])
        and np.array_equal(vote.through, old.through)
        and np.array_equal(vote.second, old.second)
        and np.array_equal(vote.full, old.full),
        "名次票数变动",
    )
    return traces, vote


def merge(a, b):
    require(
        a[["update", "through"]].equals(b[["update", "through"]])
        and (a.through <= a["update"]).all(),
        "投票不同步",
    )
    yield a
    yield b
    values = ["share", "first_good", "second_good", "average", "median"]
    q = a[["update", "through"]].copy()
    q[values] = (a[values] + b[values]) * 0.5
    differ = a.second.to_numpy() != b.second.to_numpy()
    for v in range(2, len(VOTES)):
        side = q.share.to_numpy() > 0.5 + 1.0e-12
        for j in np.flatnonzero(differ):
            if v == 3:
                side[j] = side[j - 1] if j else False
            if v == 4:
                side[j] = q.average.iat[j] > 1.0e-12
            if v == 5:
                side[j] = q["median"].iat[j] > 1.0e-12
            if v == 6:
                side[j] = False
            if v == 7:
                side[j] = True
        positive = np.where(side, q.second_good, q.first_good)
        yield q.assign(second=side, positive=positive, full=(positive > 0.25 + 1.0e-12))


def results(sets, radio, policy, early):
    votes = list(merge(*radio))
    stamps = sets[0][0].days
    begin = sets[0][3]
    require(
        len(votes) == len(VOTES) and np.array_equal(stamps, sets[1][0].days), "划分错位"
    )
    allroutes = []
    allflags = []
    tags = []
    for kind, (_, order, flags, first) in enumerate(sets):
        require(first == begin, "观察长度不同")
        for k, poll in enumerate(votes):
            path, high = rl.choose(
                policy, order[:, :, first:], flags[:, :, first:], stamps[first:], poll
            )
            allroutes.append(np.pad(path, ((0, 0), (first, 0)), constant_values=-1))
            allflags.append(
                np.broadcast_to(
                    np.pad(high, (first, 0), constant_values=False), allroutes[-1].shape
                )
            )
            tags.extend(
                [
                    dict(algo=x, ratings=kind, ballot=k, method=VOTES[k])
                    for x in rl.PROFILES
                ]
            )
    route = np.vstack(allroutes)
    stock = np.vstack(allflags)
    labels = pd.DataFrame(tags)
    data = []
    ledger = []
    for use, (prices, _, _, _) in enumerate(sets):
        for year in range(2018, 2022) if early else range(2022, 2027):
            start = max(0, int(stamps.searchsorted(str(year) + "0101")) - 1)
            daily = tr.simulate(route, stock, *prices.prices, start, len(stamps))
            values = bank.summarize(daily)
            data.append(
                pd.concat([labels, values], axis=1).assign(pool=use, begin=year)
            )
            for i, row in enumerate(tags):
                if row["algo"] == "b_r1104" or (
                    year in (2018, 2022) and row["ballot"] < 2
                ):
                    tickets = rc.recheck(
                        route[i],
                        stock[i],
                        prices.prices,
                        start,
                        stamps,
                        prices.codes,
                        values.loc[i, bank.DAILY].to_numpy(float),
                    )
                    if tickets:
                        ledger.append(
                            pd.DataFrame(tickets).assign(**row, pool=use, begin=year)
                        )
    return pd.concat(data, ignore_index=True), pd.concat(ledger, ignore_index=True)


def run_trial(trial, changed):
    clock = perf_counter()
    source = run.DIR / trial
    dest = DIR / trial / str(changed)
    policy = rl.policies()
    left, right = rl.raw(True), rl.raw(False)
    items = []
    votes = []
    for i in (0, changed):
        periods, radio = reconstruct(source, i, left, right)
        items.append(periods)
        votes.append(radio)
        print("reconstructed", i, round(perf_counter() - clock, 2), flush=True)
    scores = []
    ledgers = []
    for j in (0, 1):
        x, y = results([period[j] for period in items], votes, policy, j == 0)
        scores.append(x)
        ledgers.append(y)
    report = pd.concat(scores, ignore_index=True)
    for i, origin in enumerate((0, changed)):
        control = pd.read_csv(nested.read(source / str(origin) / "paths", "scores.csv"))
        same = report[(report.pool == i) & (report.ratings == i) & (report.ballot == i)]
        ref = same.merge(control, on=["algo", "begin"], validate="one_to_one")
        require(
            len(ref) == len(control)
            and all(
                np.allclose(ref[c + "_x"], ref[c + "_y"], atol=1e-10, rtol=1e-10)
                for c in bank.DAILY
            ),
            "原路径出现变化",
        )
    table(dest / "scores.csv", report)
    table(dest / "ledger.parquet", pd.concat(ledgers, ignore_index=True))
    table(
        dest / "votes.csv",
        pd.concat(
            [q.assign(ballot=k, method=VOTES[k]) for k, q in enumerate(merge(*votes))],
            ignore_index=True,
        ),
    )
    dump(
        dest / "audit.json",
        dict(
            changed=changed,
            method=digest(__file__),
            total=len(report),
            files={
                k: digest(dest / k)
                for k in ("scores.csv", "ledger.parquet", "votes.csv")
            },
        ),
    )
    selected = report[(report.begin == 2022) & (report.algo == "b_r1104")]
    print(
        selected.pivot(index="ballot", columns=["pool", "ratings"], values="equity")
        .round(4)
        .to_string(),
        flush=True,
    )
    print(len(report), round(perf_counter() - clock, 2), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--trial", default="complete")
    cli.add_argument("--case", type=int, default=5)
    a = cli.parse_args()
    init()
    run_trial(a.trial, a.case)


if __name__ == "__main__":
    main()
