"""先排整个模板，再由该模板中选择形态。前后两段的观察账户各自连续。"""

import argparse
from itertools import product
from time import perf_counter

import numpy as np
import pandas as pd

from . import (
    allocations,
    bank,
    basket,
    consensus as cs,
    guarded,
    period_bank as pb,
    rank_slots as slots,
    roster,
    truncate,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = guarded.DIR / "templates"
LOCKED = False
POLICY = (
    "先选模板",
    "原序",
    "首组",
    "前两组",
    "组内缩减25",
    "组内缩减50",
    "稳健前两组",
    "组内中位",
)
SOURCES = ("替换", "早期", "叠加", "近两年", "冻结2024", "2020年后", "旧样本等权")
CRITERIA = ("确认期限", "等权", "最弱")
GATES = (0, 1, 2, 3, 4, 6)
DESIGNS = (0, 1, 4, 10, 14, 24)


def lineups(values, shape, template, depth=5):
    ok = values > -1e7
    labels = np.unique(template)
    by_group = np.array(
        [
            np.median(values[(template == i) & ok])
            if ((template == i) & ok).any()
            else -1e8
            for i in labels
        ]
    )
    lower = np.array(
        [
            np.quantile(values[(template == i) & ok], 0.25)
            if ((template == i) & ok).any()
            else -1e8
            for i in labels
        ]
    )
    leaders = labels[np.argsort(-by_group, kind="stable")]
    rank = np.argsort(np.argsort(-by_group, kind="stable"))
    scores = np.stack(
        [
            values,
            values,
            values,
            values,
            0.75 * values + 0.25 * by_group[template],
            0.5 * values + 0.5 * by_group[template],
            values,
            by_group[template],
        ]
    )
    scores[:, ~ok] = -1e8
    scores[2, rank[template] > 0] = -1e8
    scores[3, rank[template] >= 2] = -1e8
    scores[6, np.argsort(np.argsort(-lower, kind="stable"))[template] >= 2] = -1e8
    chosen = np.full((len(POLICY), depth), -1, np.int16)
    for z, metric in enumerate(scores):
        # 编号由小到大作为最后一级并列处理。
        if z == 0:
            indexes = np.lexsort((-metric, rank[template]))
        elif z == 7:
            indexes = np.lexsort((-values, -metric))
        else:
            indexes = np.argsort(-metric, kind="stable")
        selected = set()
        included = set()
        for j in indexes:
            if len(selected) == depth:
                break
            code = shape[j]
            if (
                metric[j] <= -1e7
                or code in selected
                or (z == 0 and template[j] in included)
            ):
                continue
            chosen[z, len(selected)] = j
            selected.add(code)
            included.add(template[j])
    return chosen, leaders


def combine(past, recent):
    """两段分别归一。共同打分用相乘的收益与较大一段回撤，末笔浮盈不作胜负。"""
    z = past + recent
    z[:, 2] = past[:, 2] * recent[:, 2]
    z[:, 3] = np.maximum(past[:, 3], recent[:, 3])
    return z


def criteria(data):
    allscores = np.asarray(
        [utility.frame(pd.DataFrame(x, columns=bank.DAILY))[:, 0] for x in data]
    )
    result = np.stack([allscores[1], allscores.mean(axis=0), allscores.min(axis=0)])
    result[1:, (allscores <= -1e7).any(axis=0)] = -1e8
    return result


def study(past, old_days, recent, end):
    prior = [bank.observe(*x, 0, len(old_days)) for x in past]
    yr = int(np.searchsorted(old_days, "20200101"))
    last = [bank.observe(*x, yr, len(old_days)) for x in past]
    scores = criteria(prior)
    short = criteria(last)
    if not end:
        return {k: (short if k == "2020年后" else scores) for k in SOURCES}
    current = [bank.observe(*x, 0, end) for x in recent]
    total = [combine(u, v) for u, v in zip(prior, current)]
    twoyears = [bank.observe(*x, max(0, end - 480), end) for x in recent]
    current_score = criteria(current)
    all_score = criteria(total)
    avg = 0.5 * current_score + 0.5 * scores
    avg[(scores <= -1e7) | (current_score <= -1e7)] = -1e8
    return dict(
        zip(
            SOURCES,
            [
                current_score,
                scores,
                all_score,
                criteria(twoyears),
                current_score,
                criteria([combine(u, v) for u, v in zip(last, current)]),
                avg,
            ],
        )
    )


def profile():
    return (
        pd.DataFrame(
            list(product(("每年", "半年", "每季", "每月"), SOURCES, CRITERIA, POLICY)),
            columns=["cycle", "train", "basis", "method"],
        )
        .rename_axis("group")
        .reset_index()
    )


def schedules(spec, dates, past, old_days, recent, stop=None):
    groups = profile()
    size = stop or len(dates)
    orders = np.full((len(groups), 5, size), -1, np.int16)
    shape = pd.factorize(spec.setup)[0]
    template = spec.template.to_numpy()
    index = {
        (g.train, g.basis, g.method, g.cycle): g.group for g in groups.itertuples()
    }
    when = {
        period: np.r_[0, cs.calendar(dates, period, warmed=not LOCKED)]
        for period in roster.HOLD
    }
    decisions = []
    for day in when["每月"]:
        if day >= size:
            break
        score = study(past, old_days, recent, 0 if day == 0 else day + 1)
        for source, x in score.items():
            for basis, values in zip(CRITERIA, x, strict=True):
                ranks, families = lineups(values, shape, template)
                for frequency in roster.HOLD:
                    points = when[frequency]
                    if day not in points:
                        continue
                    if source == "早期" and day:
                        continue
                    if source == "冻结2024" and dates[day] >= "20250101":
                        continue
                    for label, fit in zip(POLICY, ranks):
                        i = index[source, basis, label, frequency]
                        orders[i, :, day:] = fit[:, None]
                        decisions.append(
                            dict(
                                group=i,
                                signal=dates[day],
                                seen=dates[day] if day else old_days[-1],
                                rules=" ".join(map(str, fit)),
                                templates=" ".join(map(str, families)),
                            )
                        )
    return orders, pd.DataFrame(decisions)


def run(check=True):
    tic = perf_counter()
    early = [pb.observations(True, k) for k in [1, 2, 3]]
    current = [pb.observations(False, k) for k in [1, 2, 3]]
    with np.load(pb.ROOT / "2/series.npz") as src:
        prior_days = src["dates"]
    with pb.assets(False) as b:
        g = profile()
        dates = b.dates
        order, logs = schedules(b.book, dates, early, prior_days, current)
        active = roster.gates(current[1])
        table(DIR / "members.csv", logs)
        table(DIR / "groups.csv", g)
        np.savez_compressed(
            DIR / "schedules.npz", order=order, enabled=active, days=dates
        )
        pairs = g.merge(pd.DataFrame({"gate": GATES}), how="cross")
        cfg = slots.designs().iloc[list(DESIGNS)].rename_axis("design").reset_index()
        layout = pairs.merge(cfg, how="cross").rename_axis("id").reset_index()
        table(DIR / "layout.csv", layout)
        topics = basket.contexts(b)
        matched = []
        performance = []
        navs = []
        trades = []
        print(
            "templates",
            len(order),
            len(layout),
            round(perf_counter() - tic, 2),
            flush=True,
        )
        for year in range(2022, 2027):
            first = max(0, b.stamp(str(year) + "0101") - 1)
            scores = slots.batch(
                pairs[["group", "gate"]].to_numpy(np.int32),
                cfg[["seats", "width", "kind", "themes"]].to_numpy(np.int32),
                order,
                active,
                b.picks,
                b.sold,
                topics,
                b.opening,
                b.mark,
                first,
                len(dates),
            ).reshape((-1, 4))
            f = pd.DataFrame(scores, columns=bank.DAILY)
            f[["n", "w"]] = f[["n", "w"]].astype(int)
            frame = utility.annotate(pd.concat([layout, f], axis=1))
            frame["begin"] = year
            frame["win"] = frame.w / frame.n.replace(0, np.nan)
            performance.append(frame)
            if year > 2022:
                x = frame.query(
                    "cycle=='每年' and train=='替换' and basis=='确认期限' and method=='原序' and gate==0 and design==0"
                )
                ref = pd.read_csv(
                    slots.source("evidence/verified/2") / "comparison.csv"
                )
                same = ref[(ref.algo == "m0") & (ref.begin == year)]
                require(
                    np.allclose(x[bank.DAILY].to_numpy(), same[bank.DAILY].to_numpy()),
                    "独立重选不符",
                )
            test = frame.query(
                "cycle=='每年' and basis=='确认期限' and method in ('先选模板','原序') and gate in (0,1) and design in (0,24)"
            )
            for i in np.unique(
                [
                    *test.index,
                    *frame.combined.nlargest(2).index,
                    *np.random.default_rng(year + 407).integers(0, len(frame), 4),
                ]
            ):
                row = frame.loc[i]
                h, o = cs.actual(b, order, active, topics, row, first, len(dates))
                stamp = dict(id=int(i), begin=year)
                navs.append(h.assign(**stamp))
                if len(o):
                    trades.append(o.assign(**stamp))
                matched.append(dict(**stamp, periods=len(h), bids=len(o)))
            print(
                year,
                len(frame),
                scores[0].round(4),
                len(matched),
                round(perf_counter() - tic, 1),
                flush=True,
            )
        table(DIR / "scores.parquet", pd.concat(performance, ignore_index=True))
        table(DIR / "daily.parquet", pd.concat(navs, ignore_index=True))
        table(DIR / "orders.parquet", pd.concat(trades, ignore_index=True))
        table(DIR / "checked.csv", pd.DataFrame(matched))
        cuts = []
        if check:
            for t in np.r_[cs.calendar(dates, "每年"), len(dates) - 12]:
                stop = int(t) + 1
                trim = truncate.truncate(b, stop)
                partial = [tuple(x[:, :stop] for x in branch) for branch in current]
                partial[1] = allocations.series(trim)
                same = schedules(b.book, dates, early, prior_days, partial, stop)[0]
                require(np.array_equal(same, order[:, :, :stop]), "删除未来后重选变化")
                require(
                    np.array_equal(roster.gates(partial[1]), active[:, :, :stop]),
                    "截短后停用开关变化",
                )
                cuts.append(str(dates[t]))
        dump(
            DIR / "audit.json",
            dict(
                checked=len(matched),
                cutoffs=cuts,
                designs=len(layout),
                files={
                    x.name: digest(x)
                    for x in DIR.iterdir()
                    if x.suffix in (".npz", ".csv", ".parquet")
                },
            ),
        )
        print("prefix", cuts, round(perf_counter() - tic, 2), flush=True)


def main():
    global DIR, LOCKED
    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--first-year-locked", action="store_true")
    opt = cli.parse_args()
    LOCKED = opt.first_year_locked
    DIR = guarded.DIR / ("templates_locked" if LOCKED else "templates")
    run(not opt.quick)


if __name__ == "__main__":
    main()
