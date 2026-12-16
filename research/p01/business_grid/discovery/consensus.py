"""多套时点可知的风险处理分别训练，同一账户执行。"""

from itertools import product
from time import perf_counter
import argparse
import gc
import numpy as np
import pandas as pd
from . import (
    allocations,
    bank,
    basket,
    guarded,
    period_bank as pb,
    rank_slots as slots,
    rolling,
    roster,
    truncate,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

ROOT = guarded.DIR / "consensus"
STYLES = (
    "等权",
    "确认期限",
    "最弱",
    "排序平均",
    "中位",
    "仅正式和立案",
    "含不确定",
    "全年压力",
    "四档平均",
    "形态平均",
    "部分收缩",
    "部分短期",
    "仅近年",
)
GATES = (0, 1, 3, 6, 11)
DESIGNS = (0, 1, 4, 10, 14, 24)


def calendar(dates, mode, *, warmed=False):
    step = (12, 6, 3, 1)[roster.HOLD.index(mode)]
    months = np.array([int(t[:4]) * 12 + int(t[4:6]) - 1 for t in dates])
    block = months // step
    indices = np.flatnonzero(block[1:] != block[:-1])
    if warmed:
        # 已有前期观察的策略在第一个月末就能改选。日历边界用另一种写法独立核对。
        stamps = pd.DatetimeIndex(pd.to_datetime(dates, format="%Y%m%d"))
        keys = list(zip(stamps.year, (stamps.month - 1) // step))
        expected = np.flatnonzero(~pd.Series(keys).duplicated(keep="last"))[:-1]
        require(np.array_equal(indices, expected), "换月日不符合交易日历")
        return indices
    return indices[months[indices] >= int(dates[0][:4]) * 12 + 11]


def components(cube, window, weight):
    # 四种观测值，每种 n,w,equity,dd。历史没有平仓不参与该种训练。
    def vector(z):
        return utility.frame(pd.DataFrame(z, columns=bank.DAILY))[:, weight]

    score = np.stack([vector(z) for z in cube])
    last = np.stack([vector(z) for z in window])
    common = score[:3]
    joint = common.mean(axis=0)
    tail = last[:3].mean(axis=0)
    # 同一种形态、同一完整模板，不同概念证据的四套规则相邻收缩。
    by_rule = joint.reshape(4, -1)
    viable = by_rule > -1e7
    center = (by_rule * viable).sum(axis=0) / np.maximum(1, viable.sum(axis=0))
    group = np.broadcast_to(center, by_rule.shape).ravel()
    average = (
        -pd.DataFrame(common.T)
        .rank(ascending=False, method="average")
        .mean(axis=1)
        .to_numpy()
    )
    ok = (common > -1e7).all(axis=0)
    result = np.stack(
        [
            joint,
            score[1],
            common.min(axis=0),
            average,
            np.median(common, axis=0),
            score[0],
            score[2],
            score[3],
            score.mean(axis=0),
            group,
            joint * 0.75 + group * 0.25,
            joint * 0.75 + tail * 0.25,
            tail,
        ]
    )
    result[[0, 2, 3, 4, 8, 9, 10, 11]] = np.where(
        ok[None, :], result[[0, 2, 3, 4, 8, 9, 10, 11]], -1e8
    )
    result[8, score[3] < -1e7] = -1e8
    result[11:, (last[:3] < -1e7).any(axis=0)] = -1e8
    return result


def profiles():
    return (
        pd.DataFrame(
            list(
                product(roster.HOLD, utility.CHOICES, STYLES, ("不同买点", "不同模板"))
            ),
            columns=["cycle", "weight", "style", "distinct"],
        )
        .rename_axis("group")
        .reset_index()
    )


def plan(spec, dates, bundles, select, stop=None, keep=False):
    stop = stop or len(dates)
    require(
        len(spec) == 576
        and all(
            spec.iloc[:144][["template", "setup"]]
            .reset_index(drop=True)
            .equals(
                spec.iloc[h : h + 144][["template", "setup"]].reset_index(drop=True)
            )
            for h in range(0, 576, 144)
        ),
        "模板坐标不一致",
    )
    matrix = np.full((len(select), 5, stop), -1, np.int16)
    routes = {
        freq: [int(t) for t in calendar(dates, freq) if t < stop]
        for freq in select.cycle.unique()
    }
    points = sorted(set.union(*(set(v) for v in routes.values())))
    labels = []
    choices = select.to_dict("records")
    for t in points:
        block = [bank.observe(*x, 0, t + 1) for x in bundles]
        recent = [bank.observe(*x, max(0, t + 1 - 240), t + 1) for x in bundles]
        scores = {
            weight: components(block, recent, i)
            for i, weight in enumerate(utility.CHOICES)
        }
        for pos, row in enumerate(choices):
            cycle = row["cycle"]
            if t not in routes[cycle]:
                continue
            ix = STYLES.index(row["style"])
            values = scores[row["weight"]][ix]
            lineup = roster.lineups(spec, values, row["distinct"], 5)
            change = routes[cycle].index(t) + 1
            until = routes[cycle][change] if change < len(routes[cycle]) else stop
            if lineup:
                matrix[pos, : len(lineup), t:until] = np.asarray(lineup, np.int16)[
                    :, None
                ]
            if keep:
                labels.append(
                    dict(
                        group=row["group"],
                        day=dates[t],
                        rules=" ".join(map(str, lineup)),
                        values=" ".join(f"{values[j]:.8f}" for j in lineup),
                    )
                )
    return matrix, labels


def actual(b, order, enabled, topics, row, start, end):
    k = int(row.group)
    gate = int(row.gate)
    h, o = slots.verify(b, order[k], enabled[gate], topics, row, start, end)
    v = rolling.stats(h.nav.to_numpy(), h.n.to_numpy(), h.w.to_numpy(), 0, len(h))
    require(
        np.allclose(v, row[bank.DAILY].to_numpy(float), atol=1e-10, rtol=1e-10),
        "仓位模拟与逐日独立重演不符",
    )
    return h, o


def truncate_checks(early, bundles, spec, dates, groups, order, enabled):
    checks = []
    probes = np.unique(np.r_[calendar(dates, "每年"), len(dates) - 12])
    subplans = groups.loc[
        (groups.weight == "combined") & (groups.distinct == "不同买点")
    ].reset_index(drop=True)
    for last in probes:
        end = int(last) + 1
        partial = [tuple(v[:, :end] for v in branch) for branch in bundles]
        short = plan(spec, dates, partial, subplans, stop=end)[0]
        require(
            np.array_equal(short, order[subplans.group.to_numpy(), :, :end]),
            "截短后名单不符",
        )
        require(
            np.array_equal(roster.gates(partial[1]), enabled[:, :, :end]),
            "截短后状态开关变化",
        )
        checks.append(
            dict(
                day=dates[last],
                groups=len(subplans),
                through=end,
                branches=len(partial),
            )
        )
    # 每个风险情形都清除截点后的价格、卖出时点、未发生的开盘。
    for stage in range(1, 5):
        with pb.assets(early, stage) as sim:
            for check in checks:
                stop = check["through"]
                trimmed = truncate.truncate(sim, stop)
                z = allocations.series(trimmed)
                for x, y in zip(z, bundles[stage - 1]):
                    require(np.array_equal(x, y[:, :stop]), "隔离未来后观察曲线变化")
        del sim
        gc.collect()
    return checks


def compute(early, check=True):
    tic = perf_counter()
    folder = ROOT / ("past" if early else "recent")
    bundles = [pb.observations(early, j) for j in range(1, 5)]
    groups = profiles()
    enabled = roster.gates(bundles[1])
    pairs = groups.merge(pd.DataFrame({"gate": GATES}), how="cross")
    cfg = slots.designs().iloc[list(DESIGNS)].rename_axis("design").reset_index()
    records = pairs.merge(cfg, how="cross").rename_axis("id").reset_index()
    with pb.assets(early) as b:
        dates = b.dates
        spec = b.book
        topics = basket.contexts(b)
        order, logs = plan(spec, dates, bundles, groups, keep=True)
        table(folder / "members.csv", pd.DataFrame(logs))
        folder.mkdir(exist_ok=True, parents=True)
        np.savez_compressed(
            folder / "orders.npz", order=order, enabled=enabled, days=dates
        )
        table(folder / "layout.csv", records)
        paths = []
        transactions = []
        results = []
        matched = []
        for year in range(int(dates[0][:4]) + 1, int(dates[-1][:4]) + 1):
            first = b.stamp(str(year) + "0101") - 1
            scores = slots.batch(
                pairs[["group", "gate"]].to_numpy(np.int32),
                cfg[["seats", "width", "kind", "themes"]].to_numpy(np.int32),
                order,
                enabled,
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
            frame = utility.annotate(pd.concat([records, f], axis=1))
            frame["begin"] = year
            frame["win"] = frame.w / frame.n.replace(0, np.nan)
            results.append(frame)
            if not early:
                reference = pd.read_parquet(slots.root("verified/2") / "scores.parquet")
                r = reference.loc[
                    (reference.begin == year) & (reference.id == 0), bank.DAILY
                ].to_numpy(float)
                central = frame.query(
                    "cycle=='每年' and weight=='combined' and style=='确认期限' and distinct=='不同买点' and design==0 and gate==0"
                )
                require(
                    np.allclose(central[bank.DAILY].to_numpy(), r), "还原已知双仓不符"
                )
            tests = frame.query(
                "cycle=='每年' and weight=='combined' and distinct=='不同买点' and gate in (0,1) and design in (0,24)"
            )
            for i in np.unique(
                [
                    *tests.index,
                    *frame.combined.nlargest(2).index,
                    *np.random.default_rng(year + 7).integers(0, len(frame), 5),
                ]
            ):
                row = frame.loc[i]
                h, o = actual(b, order, enabled, topics, row, first, len(dates))
                mark = dict(id=int(i), begin=year)
                paths.append(h.assign(**mark))
                if len(o):
                    transactions.append(o.assign(**mark))
                matched.append(dict(**mark, periods=len(h), bids=len(o)))
            print(
                year,
                len(frame),
                scores[0].round(4),
                len(matched),
                round(perf_counter() - tic, 1),
                flush=True,
            )
        table(folder / "scores.parquet", pd.concat(results, ignore_index=True))
        table(folder / "daily.parquet", pd.concat(paths, ignore_index=True))
        table(folder / "orders.parquet", pd.concat(transactions, ignore_index=True))
        table(folder / "matched.csv", pd.DataFrame(matched))
    del b
    gc.collect()
    checks = (
        truncate_checks(early, bundles, spec, dates, groups, order, enabled)
        if check
        else []
    )
    if checks:
        table(folder / "cutoffs.csv", pd.DataFrame(checks))
    dump(
        folder / "audit.json",
        dict(
            profiles=len(records),
            matches=len(matched),
            prefix=checks,
            files={
                f.name: digest(f)
                for f in folder.iterdir()
                if f.suffix in (".csv", ".npz", ".parquet")
            },
        ),
    )
    print(folder, "审计", len(checks), flush=True)


def main():
    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("--period", choices=("past", "recent", "both"), default="both")
    cli.add_argument("--quick", action="store_true")
    args = cli.parse_args()
    for early in [True, False]:
        if args.period == ("recent" if early else "past"):
            continue
        compute(early, not args.quick)


if __name__ == "__main__":
    main()
