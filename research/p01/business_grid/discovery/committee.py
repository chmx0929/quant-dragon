"""比较月末合并之前已可计算的 S、C、R 规则库，临界并列全部保留。"""

import argparse
from itertools import product
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    bank,
    basket,
    continuity as ct,
    nested,
    period_bank as pb,
    regime as rg,
    smooth,
    utility,
)
from .common import digest, dump, init, table
from ..settings import require

DIR = rg.DIR.parent / "committee"
FAMILIES = ("S", "C", "R")
MEASURES = nested.METHODS
FRACTIONS = (10, 1, 25, 100, 0)
FREQUENCY = ("每月", "每年", "冻结")
BLOC = ("SCR", "S", "C", "R", "SC", "SR", "CR")
OPTIONS = ("开启才投", "跟随多数", "只投提案")
REQUIRED = (10, 0, 25)
WEIGHTS = (0.5, 0.4, 0.6, 1.0)


def sources(early):
    name = "past" if early else "recent"
    saved = nested.DIR / name
    folder = rg.DIR / name
    pool = pd.read_csv(nested.read(saved, "pool.csv"))
    menu = pd.read_csv(nested.read(folder, "layout.csv"))
    keep = pool.keep.to_numpy(bool)
    limited = menu[(menu["first"] == 0.5) & (menu.choice != "不分状态")].copy()
    with (
        np.load(nested.read(saved, "schedule.npz")) as m,
        np.load(nested.read(folder, "schedule.npz")) as q,
    ):
        require(
            np.array_equal(m["days"], q["days"])
            and np.array_equal(m["enabled"], q["enabled"]),
            "观察账户或日历漂移",
        )
        order = m["order"]
        extra = q["order"]
        active = m["enabled"]
        days = m["days"]
    limited["kind"] = "R"
    limited["group"] += len(order)
    fields = ["kind", "id", "group", "gate"]
    policies = pd.concat([pool[keep][fields], limited[fields]], ignore_index=True)
    order = np.concatenate((order, extra), axis=0)
    require(
        policies.groupby("kind", sort=False).size().tolist() == [15120, 25704, 11664]
        and policies.group.max() < len(order),
        "方法数错误",
    )
    return policies, order, active, days, keep


def accounts(early):
    name = "past" if early else "recent"
    policy, order, flags, days, keep = sources(early)
    with np.load(nested.read(nested.DIR / name, "accounts.npz")) as s:
        dates = s["days"]
        old = [s[v][keep] for v in ("nav", "n", "w")]
    tail = policy[policy.kind == "R"]
    with pb.assets(early) as b:
        first = b.stamp(dates[0])
        require(
            np.array_equal(b.dates, days) and np.array_equal(days[first:], dates),
            "观察日历有变",
        )
        keys = tail[["group", "gate"]].to_numpy(np.int32)
        fresh = nested.candidates(
            keys, order, flags, b.picks, b.sold, b.opening, b.mark, first, len(days)
        )
    base = (
        pd.read_parquet(
            nested.read(rg.DIR / name, "scores.parquet"),
            filters=[("begin", "=", 2018 if early else 2022)],
        )
        .set_index("id")
        .loc[tail.id, bank.DAILY]
    )
    require(
        np.allclose(
            bank.summarize(fresh)[bank.DAILY], base, atol=1.0e-10, rtol=1.0e-10
        ),
        "R 规则历史复原错误",
    )
    return (
        policy,
        dates,
        tuple(np.vstack((a, b)) for a, b in zip(old, fresh, strict=True)),
    )


def prepare():
    start = perf_counter()
    models, previous, old = accounts(True)
    print(
        "past", len(models), len(previous), round(perf_counter() - start, 1), flush=True
    )
    configs, dates, new = accounts(False)
    require(
        models.equals(configs)
        and previous[-1] == "20211231"
        and dates[0] == "20220104",
        "相邻时间段或编号错误",
    )
    history = smooth.stitching([old], [new])[0]
    del old, new
    table(DIR / "pool.csv", models)
    points = nested.boundary(dates, "每月")
    observed = np.asarray([len(previous) + int(t) + (int(t) > 0) for t in points], int)
    data = []
    audit = []
    all_days = np.concatenate([previous, dates])
    for offset, t in enumerate(observed):
        z = nested.metrics(history, t)
        if offset % 8 == 0 or offset + 1 == len(observed):
            alt = nested.direct(history, t)
            require(
                np.allclose(z, alt, atol=1e-10, rtol=1e-10, equal_nan=True),
                "月末评分复算失败",
            )
            print("verified", t, offset, round(perf_counter() - start, 2), flush=True)
            audit.append(str(all_days[t - 1]))
        data.append(z)
    np.savez_compressed(
        DIR / "ratings.npz",
        ratings=np.around(data, 10),
        points=points,
        dates=dates,
        observed=all_days[observed - 1],
    )
    dump(
        DIR / "audit.json",
        dict(
            accounts=len(models),
            checked=audit,
            months=len(points),
            files={k: digest(DIR / k) for k in ("ratings.npz", "pool.csv")},
        ),
    )


def eligible(value, percent):
    use = np.flatnonzero(np.isfinite(value))
    if not len(use):
        return use
    top = max(1, (len(use) * percent + 99) // 100)
    threshold = np.partition(value[use], -top)[-top]
    return use[value[use] >= threshold]


def calendars(dates, points):
    for interval in FREQUENCY:
        offsets = nested.boundary(dates, interval)
        index = points.searchsorted(offsets)
        require(np.array_equal(points[index], offsets), "并非月末")
        yield interval, np.repeat(index, np.diff(np.r_[offsets, len(dates)]))


def nominees(settings, ratings):
    members = []
    rows = []
    categories = settings.kind.to_numpy()
    for style, percent in product(range(len(MEASURES)), FRACTIONS):
        for family in FAMILIES:
            pool = np.flatnonzero(categories == family)
            for month in range(len(ratings)):
                take = pool[eligible(ratings[month, pool, style], percent)]
                rows.append(
                    dict(
                        method=MEASURES[style],
                        fraction=percent,
                        family=family,
                        month=month,
                        count=len(take),
                        minimum=ratings[month, take, style].min()
                        if len(take)
                        else np.nan,
                    )
                )
                members.append(take.astype(np.int32))
    frame = pd.DataFrame(rows)
    line = frame["count"].to_numpy()
    indptr = np.r_[0, np.cumsum(line)]
    return frame, indptr, np.concatenate(members)


def prepare_nominees():
    settings = pd.read_csv(nested.read(DIR, "pool.csv"))
    with np.load(nested.read(DIR, "ratings.npz")) as s:
        ratings = s["ratings"]
        periods = s["points"]
        dates = s["dates"]
        seen = s["observed"]
    result, ptr, m = nominees(settings, ratings)
    result["signal"] = dates[periods[result.month]]
    result["cutoff"] = seen[result.month]
    require(result["cutoff"].le(result.signal).all(), "评分越过信号日")
    for row in result.iloc[::87].itertuples():
        value = ratings[row.month, :, MEASURES.index(row.method)]
        mask = (settings.kind.to_numpy() == row.family) & np.isfinite(value)
        selected = m[ptr[row.Index] : ptr[row.Index + 1]]
        expected = np.flatnonzero(mask)
        if len(expected):
            num = max(1, int(np.ceil(len(expected) * row.fraction / 100.0)))
            floor = sorted(value[expected], reverse=True)[num - 1]
            expected = expected[value[expected] >= floor]
        require(np.array_equal(selected, expected), "票池错误")
    table(DIR / "months.csv", result)
    np.savez_compressed(DIR / "elections.npz", offsets=ptr, nominees=m)
    dump(
        DIR / "elections.json",
        dict(files={k: digest(DIR / k) for k in ("months.csv", "elections.npz")}),
    )
    print(len(result), len(m), int(result["count"].min()), flush=True)


@njit(cache=True, parallel=True)
def tally(calendar, ptr, pool, keys, order, flags, picks):
    subjects = len(picks)
    n = len(calendar)
    res = np.zeros((n, 3, 3, subjects), np.int32)
    sizes = np.empty((n, 3), np.int64)
    for t in prange(n):
        for j in range(3):
            start, end = ptr[j, calendar[t]], ptr[j, calendar[t] + 1]
            sizes[t, j] = max(1, end - start)
            for k in range(start, end):
                group, g = keys[pool[k]]
                for pos in range(2):
                    x = order[group, pos, t]
                    if x >= 0:
                        res[t, j, 0, x] += 1
                        if flags[g, x, t]:
                            res[t, j, 1, x] += 1
                            if picks[x, t] >= 0:
                                res[t, j, 2, x] += 1
    return res, sizes


@njit(cache=True, parallel=True)
def combine(families, limits, sizes, res, kinds):
    # 三类票数以总人数乘积为整数公分母。分数完全一样时小编号优先。
    n = len(sizes)
    width = len(kinds)
    take = len(limits)
    selected = np.full((len(families), 3, take, 2, n), -1, np.int16)
    for index in prange(n * len(families)):
        t = index // len(families)
        k = index % len(families)
        g = sizes[t, 0] * sizes[t, 1] * sizes[t, 2]
        scales = g // sizes[t] * families[k]
        total = np.sum(families[k]) * g
        for choice in range(3):
            layer = 1 if choice == 0 else (0 if choice == 1 else 2)
            first = -1
            second = -1
            left = 0
            right = 0
            for rule in range(width):
                v = (
                    res[t, 0, layer, rule] * scales[0]
                    + res[t, 1, layer, rule] * scales[1]
                    + res[t, 2, layer, rule] * scales[2]
                )
                if v <= right:
                    continue
                if v > left:
                    if first >= 0 and kinds[rule] != kinds[first]:
                        right = left
                        second = first
                    first = rule
                    left = v
                elif kinds[rule] != kinds[first]:
                    second = rule
                    right = v
            for j in range(2):
                r = first if not j else second
                value = left if not j else right
                if r < 0:
                    continue
                if choice == 1:
                    y = (
                        res[t, 0, 1, r] * scales[0]
                        + res[t, 1, 1, r] * scales[1]
                        + res[t, 2, 1, r] * scales[2]
                    )
                    if y * 2 <= value:
                        continue
                for h in range(take):
                    if value * 100 >= total * limits[h]:
                        selected[k, choice, h, j, t] = r
    return selected


def standard(day, policies, order, flags, picks, nominees_by_family, setup):
    # 使用 Python 的有理数及排序独立验票，不能使用后续成交与否。
    from fractions import Fraction
    from collections import Counter

    candidate = []
    for ids in nominees_by_family:
        chosen = policies.iloc[ids]
        entries = order[chosen.group.to_numpy(), :, day]
        key = np.broadcast_to(chosen.gate.to_numpy()[:, None], entries.shape)
        present = entries >= 0
        active = present & flags[key, entries, day]
        proposed = active & (picks[entries, day] >= 0)
        candidate.append(
            [
                {
                    r: Fraction(x, max(1, len(chosen)))
                    for r, x in Counter(entries[mask]).items()
                }
                for mask in (present, active, proposed)
            ]
        )
    decisions = []
    counts = []
    for name in BLOC:
        include = [j for j, v in enumerate(FAMILIES) if v in name]
        sums = []
        for category in range(3):
            stack = Counter()
            for j in include:
                stack.update(candidate[j][category])
            sums.append({k: v / len(include) for k, v in stack.items()})
        for i in (1, 0, 2):
            votes = sums[i]
            ranked = sorted(votes, key=lambda r: (-votes[r], r))
            if ranked:
                first = ranked[0]
                cohort = [r for r in ranked if setup[r] != setup[first]]
                ranked = [first] + cohort[:1]
            for limit in REQUIRED:
                out = [-1, -1]
                for j, r in enumerate(ranked):
                    if votes[r] * 100 >= limit and (
                        i != 0 or sums[1].get(r, 0) * 2 > votes[r]
                    ):
                        out[j] = r
                    if name == BLOC[0] and i == 1 and limit == REQUIRED[0]:
                        counts.append(
                            dict(
                                slot=j,
                                expert=r,
                                vote=float(votes[r]),
                                passed=out[j] >= 0,
                            )
                        )
                decisions.append(out)
    return np.asarray(decisions), counts


def run_votes():
    import json

    clock = perf_counter()
    policies, order, flags, days, _ = sources(False)
    with np.load(nested.read(DIR, "ratings.npz")) as z:
        points = z["points"]
        require(np.array_equal(days, z["dates"]), "信号日历不符")
    path = DIR / "elections.npz"
    require(
        digest(path)
        == json.loads((DIR / "elections.json").read_bytes())["files"][path.name],
        "原始提名改变",
    )
    with np.load(path) as z:
        pool, ptr = z["nominees"], z["offsets"]
    with pb.assets(False) as b:
        picks = b.picks.copy()
        shapes = pd.factorize(b.book.setup)[0]
    keys = policies[["group", "gate"]].to_numpy(np.int32)
    family = np.asarray([[int(g in name) for g in FAMILIES] for name in BLOC], np.int64)
    plans = []
    proposals = []
    counts = []
    checks = []
    length = len(points)
    sample_days = set(np.r_[points, points + 1, len(days) - 1].tolist())
    rng = np.random.default_rng(1761)
    for slot, (measure, fraction) in enumerate(product(MEASURES, FRACTIONS)):
        start = slot * 3 * length
        idx = np.asarray(
            [ptr[start + j * length : start + (j + 1) * length + 1] for j in range(3)]
        )
        for interval, calendar in calendars(days, points):
            data, size = tally(calendar, idx, pool, keys, order, flags, picks)
            vote = combine(
                family, np.asarray(REQUIRED, np.int64), size, data, shapes
            ).reshape((-1, 2, len(days)))
            inspect = sorted(
                sample_days if not plans else set(rng.integers(len(days), size=2))
            )
            for t in inspect:
                m = calendar[t]
                ids = [pool[x[m] : x[m + 1]] for x in idx]
                true, summary = standard(t, policies, order, flags, picks, ids, shapes)
                require(np.array_equal(true, vote[:, :, t]), "提名错误 " + days[t])
                checks.append(
                    dict(
                        signal=days[t],
                        reference=days[points[m]],
                        measure=measure,
                        fraction=fraction,
                        interval=interval,
                    )
                )
                if not plans:
                    counts.extend(dict(signal=days[t], **r) for r in summary)
            for bloc, method, minimum in product(BLOC, OPTIONS, REQUIRED):
                plans.append(
                    dict(
                        group=len(plans),
                        measure=measure,
                        fraction=fraction,
                        interval=interval,
                        bloc=bloc,
                        method=method,
                        minimum=minimum,
                    )
                )
            proposals.append(vote)
        print(
            slot,
            measure,
            fraction,
            len(plans),
            round(perf_counter() - clock, 1),
            flush=True,
        )
    compiled = np.concatenate(proposals, axis=0)
    require(
        len(compiled) == len(plans) and compiled.max() < len(shapes), "开关范围错误"
    )
    table(DIR / "groups.csv", pd.DataFrame(plans))
    table(DIR / "checked.csv", pd.DataFrame(checks))
    table(DIR / "votes.csv", pd.DataFrame(counts))
    np.savez_compressed(DIR / "schedule.npz", order=compiled, days=days)
    dump(
        DIR / "vote.json",
        dict(
            groups=len(plans),
            days=len(days),
            observations=len(checks),
            files={
                k: digest(DIR / k)
                for k in ("groups.csv", "checked.csv", "votes.csv", "schedule.npz")
            },
        ),
    )


def simulation():
    import json

    tic = perf_counter()
    header = json.loads((DIR / "vote.json").read_bytes())
    for name, sha in header["files"].items():
        require(digest(DIR / name) == sha, "投票改动")
    with np.load(DIR / "schedule.npz") as raw:
        order = raw["order"]
        days = raw["days"]
    configs = pd.read_csv(DIR / "groups.csv")
    configs["gate"] = 0
    layout = (
        configs.merge(pd.DataFrame(dict(first=WEIGHTS)), how="cross")
        .rename_axis("id")
        .reset_index()
    )
    table(DIR / "layout.csv", layout)
    scores = []
    histories = []
    orders = []
    all_settings = configs[["group", "gate"]].to_numpy(np.int32)
    with pb.assets(False) as b:
        topics = basket.contexts(b)
        enabled = np.ones((1, *b.picks.shape), bool)
        require(np.array_equal(days, b.dates), "日历变化")
        for year in range(2022, 2027):
            start = max(0, b.stamp(str(year) + "0101") - 1)
            raw = ct.grid(
                all_settings,
                order,
                enabled,
                b.picks,
                b.sold,
                b.opening,
                b.mark,
                start,
                len(days),
                np.asarray(WEIGHTS),
            ).reshape(-1, 4)
            f = pd.DataFrame(raw, columns=bank.DAILY)
            f[["n", "w"]] = f[["n", "w"]].astype(int)
            f["win"] = f.w / f.n.replace(0, np.nan)
            perf = utility.annotate(pd.concat([layout, f], axis=1)).assign(begin=year)
            scores.append(perf)
            audit = np.unique(
                np.r_[
                    0,
                    1,
                    np.arange(7) * 36,
                    252,
                    504,
                    12,
                    24,
                    perf.nlargest(5, "combined").index,
                    np.random.default_rng(year + 28).integers(len(perf), size=6),
                ]
            )
            for key in audit:
                h, o = ct.verify(
                    b, order, enabled, topics, perf.loc[key], start, len(days)
                )
                histories.append(h.assign(id=key, begin=year))
                if len(o):
                    orders.append(o.assign(id=key, begin=year))
            print(
                year,
                len(perf),
                raw[0].round(4).tolist(),
                round(perf_counter() - tic, 1),
                flush=True,
            )
    table(DIR / "scores.parquet", pd.concat(scores, ignore_index=True))
    table(DIR / "daily.parquet", pd.concat(histories, ignore_index=True))
    table(DIR / "orders.parquet", pd.concat(orders, ignore_index=True))
    dump(
        DIR / "comparison.json",
        dict(
            settings=len(layout),
            paths=len(histories),
            files={
                k: digest(DIR / k)
                for k in (
                    "layout.csv",
                    "scores.parquet",
                    "daily.parquet",
                    "orders.parquet",
                    "vote.json",
                )
            },
        ),
    )


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("step", choices=("build", "vote", "run"))
    opt = p.parse_args()
    if opt.step == "build":
        prepare()
        prepare_nominees()
    elif opt.step == "vote":
        run_votes()
    else:
        simulation()


if __name__ == "__main__":
    main()
