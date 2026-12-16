"""在实际开放的来源中重排双仓。预测规则没有可回看的历史时不追溯训练。"""

from itertools import product
from time import perf_counter
from dataclasses import dataclass
import argparse
import json
import pandas as pd
import numpy as np
from numba import njit, prange
from . import (
    bank,
    basket,
    capital_menu,
    continuity as ct,
    guard_allocation as ga,
    roster,
    smooth,
    utility,
)
from .common import init, dump, table, digest
from ..settings import require

CYCLES = ("每月", "每季", "半年", "每年")
WINDOWS = (480, 240, 720, 960, -1)
SHRINK = (0.5, 0.25, 0.75, 0.0)
MARGINS = (0.25, 0.0, 0.5)
GATES = (4, 0, 1, 3, 5, 6)
WEIGHTS = (0.5, 0.4, 0.6, 1.0)
DIR = ga.DIR / "switch"
SCORE_MISS = -1.0e8
SCOPE = (
    "全部",
    "价格规则",
    "资金规则",
    "技术",
    "模型",
    "只用冻结",
    "只用扩窗",
    "财报支持",
    "同群优先",
    "不加资金",
    "只用资金扩展",
    "不同模板",
    "不同来源",
    "一源一票",
    "技术防守",
    "价格搭档",
    "双技术分仓",
)


@dataclass
class View:
    spec: pd.DataFrame
    days: np.ndarray
    prefix: int
    born: np.ndarray
    data: tuple
    enabled: np.ndarray


def package(early):
    path = ga.DIR / ("prior" if early else "recent")
    info = json.loads((path / "audit.json").read_bytes())
    for name in ("spec.csv", "history.npz"):
        require(digest(path / name) == info["files"][name], "资金规则库变更")
    spec = pd.read_csv(path / "spec.csv")
    with np.load(path / "history.npz") as f:
        return spec, f["days"], tuple(f[key] for key in ("nav", "n", "w"))


def warm(early):
    spec, days, current = package(early)
    born = np.zeros(len(spec), np.int32)
    prefix = 0
    if not early:
        old, d, prior = package(True)
        prefix = len(d)
        where = pd.MultiIndex.from_frame(spec).get_indexer(
            pd.MultiIndex.from_frame(old)
        )
        require(
            np.array_equal(where, np.flatnonzero(spec.kind.isin(ga.OLD)))
            and d[-1] < days[0],
            "前后规则不一",
        )
        born[~spec.kind.isin(ga.OLD).to_numpy()] = prefix
        prepared = []
        for i, v in enumerate(prior):
            series = np.full((len(spec), prefix), int(i == 0), v.dtype)
            series[where] = v
            prepared.append(series)
        current = smooth.stitching([prepared], [current])[0]
    return View(
        spec,
        days,
        prefix,
        born,
        current,
        np.ascontiguousarray(roster.gates(current)[:, :, prefix:]),
    )


def selectors(spec):
    fields = capital_menu.families(spec)
    tech = fields["技术"]
    price = spec.kind == "lagged"
    fund = spec.kind == "flow"
    fields.update(
        价格规则=price,
        只用冻结=spec.kind.isin(["locked", "fund_locked"]),
        只用扩窗=spec.kind.isin(["warm", "fund_warm"]),
    )
    domains = []
    for mode in SCOPE:
        if mode in fields:
            options = (fields[mode], fields[mode])
        elif mode == "技术防守":
            options = (tech, ~tech)
        elif mode == "价格搭档":
            options = (price, ~price)
        elif mode == "双技术分仓":
            options = (price, fund)
        else:
            options = (fields["全部"], fields["全部"])
        domains.append(np.stack(options))
    shape = pd.factorize(np.where(tech, "技术|", "预测|") + spec.setup)[0]
    templates = pd.factorize(
        np.where(tech, "技术|", "预测|") + spec.template.astype(str)
    )[0]
    source = pd.factorize(spec.kind)[0]
    labels = [
        templates
        if key == "不同模板"
        else source
        if key in ("不同来源", "一源一票")
        else shape
        for key in SCOPE
    ]
    return np.asarray(domains), np.asarray(labels, np.int32)


def settings(early):
    names = (
        list(SCOPE)
        if not early
        else [SCOPE[i] for i in (0, 1, 2, 7, 8, 11, 12, 13, 16)]
    )
    main = pd.DataFrame(
        product(CYCLES, WINDOWS, SHRINK, MARGINS, names),
        columns=["cycle", "window", "shrink", "margin", "scope"],
    )
    plans = main.rename_axis("group").reset_index()
    pairs = plans.merge(pd.DataFrame(dict(gate=GATES)), how="cross")
    grid = (
        pairs.merge(pd.DataFrame(dict(first=WEIGHTS)), how="cross")
        .rename_axis("id")
        .reset_index()
    )
    primary = grid.index[
        grid.group.lt(len(names)) & grid.gate.eq(4) & grid["first"].eq(0.5)
    ].tolist()
    return plans, pairs, grid, primary


def report(bundle, stop, born, width):
    span = (240, 480, 720) if width == -1 else (width,)
    if stop < max(span):
        return np.full(len(born), SCORE_MISS)
    values = np.column_stack(
        [
            utility.frame(
                pd.DataFrame(bank.observe(*bundle, stop - w, stop), columns=bank.DAILY)
            )[:, 0]
            for w in span
        ]
    )
    score = values.mean(axis=1)
    score[(values <= -1.0e7).any(axis=1) | (stop - born < max(span))] = SCORE_MISS
    return score


def shrinkage(raw, templates, fraction):
    frame = pd.DataFrame(raw.T)
    typical = (
        frame.where(frame > -1.0e7)
        .groupby(templates, sort=False)
        .transform("median")
        .to_numpy()
        .T
    )
    return np.where(
        raw > -1.0e7, (1.0 - fraction) * raw + fraction * typical, SCORE_MISS
    )


def prepare(view, points, width):
    return np.stack(
        [
            report(view.data, view.prefix + (day + 1 if day else 0), view.born, width)
            for day in points
        ]
    )


@njit(cache=True, parallel=True)
def settle(grades, periods, masks, types, margins, fallback):
    jobs = len(masks) * len(margins)
    output = np.full((jobs, 2, len(grades)), -1, np.int16)
    for job in prange(jobs):
        opt = job % len(masks)
        bonus = margins[job // len(masks)]
        last0 = last1 = -1
        for tick in range(len(grades)):
            if not periods[tick]:
                output[job, 0, tick] = last0
                output[job, 1, tick] = last1
                continue
            for seat in range(2):
                value = -1.0e7
                pick = -1
                for retry in range(2):
                    if retry == 1 and (seat == 0 or not fallback[opt] or pick >= 0):
                        break
                    for candidate in range(grades.shape[1]):
                        if not masks[opt, seat - retry, candidate]:
                            continue
                        if (
                            seat
                            and output[job, 0, tick] >= 0
                            and types[opt, candidate]
                            == types[opt, output[job, 0, tick]]
                        ):
                            continue
                        z = grades[tick, candidate]
                        if z <= -1.0e7:
                            continue
                        if candidate == last0 or candidate == last1:
                            z += bonus
                        if z > value:
                            pick = candidate
                            value = z
                output[job, seat, tick] = pick
            last0 = output[job, 0, tick]
            last1 = output[job, 1, tick]
    return output


def schedule(view, plans, stop=None):
    spec = view.spec
    n = len(view.days) if stop is None else stop
    masks, types = selectors(spec)
    templates = pd.factorize(pd.MultiIndex.from_frame(spec[["kind", "template"]]))[0]
    pts = ct.slices(view.days, "每月", view.prefix)
    pts = pts[pts < n]
    out = np.full((len(plans), 2, n), -1, np.int16)
    if len(pts) == 0:
        return out
    durations = np.diff(np.r_[pts, n])
    names = plans.scope.unique().tolist()
    codes = [SCOPE.index(c) for c in names]
    fallback = np.asarray([name == "技术防守" for name in names])
    for width in WINDOWS:
        raw = prepare(view, pts, width)
        for frac in SHRINK:
            grades = shrinkage(raw, templates, frac)
            for cycle in CYCLES:
                periods = np.isin(pts, ct.slices(view.days, cycle, view.prefix))
                group = plans[
                    (plans.window == width)
                    & (plans.shrink == frac)
                    & (plans.cycle == cycle)
                ]
                require(len(group) == len(codes) * len(MARGINS), "选择组合缺失")
                chosen = settle(
                    grades,
                    periods,
                    masks[codes],
                    types[codes],
                    np.asarray(MARGINS),
                    fallback,
                )
                if "一源一票" in names:
                    # 各来源先取本来源第一名。对前两名来源各限一个席位，不设来源顺序。
                    # 先比同类百分位，百分位相同以实际分为准，实际分用有界单调变换。
                    versions = (
                        pd.DataFrame(grades.T)
                        .where(grades.T > -1.0e7)
                        .groupby(spec.kind, sort=False)
                        .rank(method="max", pct=True)
                        .to_numpy()
                        .T
                    )
                    rankings = np.where(
                        grades > -1.0e7,
                        versions * 4.0 - 2.0 + 1.0e-9 * np.arctan(grades),
                        SCORE_MISS,
                    )
                    sub = names.index("一源一票")
                    chosen[sub :: len(names)] = settle(
                        rankings,
                        periods,
                        masks[[codes[sub]]],
                        types[[codes[sub]]],
                        np.asarray(MARGINS),
                        np.array([False]),
                    )
                out[group.index, :, pts[0] :] = np.repeat(chosen, durations, axis=2)
    return out


def boundaries(view, plan, table0):
    tests = []
    for t in np.r_[ct.slices(view.days, "每年", view.prefix), len(view.days) - 21]:
        end = int(t) + 1
        short = tuple(x[:, : end + view.prefix] for x in view.data)
        trimmed = View(view.spec, view.days, view.prefix, view.born, short, None)
        require(
            np.array_equal(table0[:, :, :end], schedule(trimmed, plan, end))
            and np.array_equal(
                view.enabled[:, :, :end], roster.gates(short)[:, :, view.prefix :]
            ),
            "截尾影响了规则",
        )
        tests.append(str(view.days[t]))
    return tests


def chronology(view, plans, book):
    from .smooth_review import normalized

    spec = view.spec
    masks, types = selectors(spec)
    updates = []
    for index, row in plans.iterrows():
        key = SCOPE.index(row.scope)
        last = []
        if index >= plans.scope.nunique():
            break
        for t in ct.slices(view.days, "每月", view.prefix):
            end = view.prefix + (t + 1 if t else 0)
            args = book[index, :, t].tolist()
            if end < 480:
                require(args == [-1, -1], "历史不够但已启用")
                continue
            # 无收回款项的退市情形按全损处理。观察账户已归零，之后不能再用于选参。
            allowed = (view.born + 480 <= end) & (view.data[0][:, end - 1] > 0)
            values = np.full(len(view.born), np.nan)
            values[allowed] = normalized(
                tuple(x[allowed, :end] for x in view.data), end - 480, end
            )
            x = pd.Series(values)
            median = x.groupby([spec.kind, spec.template]).transform("median")
            real = (x + median) * 0.5
            if row.scope == "一源一票":
                real = (
                    4.0 * real.groupby(spec.kind).rank(pct=True, method="max")
                    - 2.0
                    + 1.0e-9 * np.arctan(real)
                )
            total = real + 0.25 * real.index.isin(last)
            chosen = []
            for i in range(2):
                allowed = masks[key, i].copy()
                if i and chosen[0] >= 0:
                    allowed &= types[key] != types[key, chosen[0]]
                if (
                    row.scope == "技术防守"
                    and i == 1
                    and not np.isfinite(total[allowed]).any()
                ):
                    allowed = masks[key, 0].copy()
                    if chosen[0] >= 0:
                        allowed &= types[key] != types[key, chosen[0]]
                take = total.where(allowed).dropna()
                front = -1 if len(take) == 0 else int(take.idxmax())
                bid = args[i]
                require(
                    front == bid
                    or (
                        front >= 0
                        and bid >= 0
                        and bid in take.index
                        and abs(float(take.loc[front] - take.loc[bid])) < 1.0e-10
                    ),
                    "独立排名不符",
                )
                chosen.append(bid)
                updates.append(
                    dict(
                        group=index,
                        scope=row.scope,
                        t=t,
                        day=view.days[t],
                        cutoff=view.days[t] if t or not view.prefix else "20211231",
                        slot=i,
                        expert=bid,
                        origin=spec.kind.iat[bid] if bid >= 0 else "",
                        start=end - 480,
                        stop=end,
                        score=total.loc[bid] if bid >= 0 else np.nan,
                        raw=x.loc[bid] if bid >= 0 else np.nan,
                    )
                )
            last = chosen
    return pd.DataFrame(updates)


def run(early, verify=True):
    clock = perf_counter()
    path = DIR / ("prior" if early else "recent")
    view = warm(early)
    plan, pairs, grid, primary = settings(early)
    table(path / "layout.csv", grid)
    orders = schedule(view, plan)
    np.savez_compressed(
        path / "schedule.npz", order=orders, enabled=view.enabled, days=view.days
    )
    print(
        "ranked", orders.shape, len(grid), round(perf_counter() - clock, 2), flush=True
    )
    table(path / "updates.csv", chronology(view, plan, orders))
    marks = boundaries(view, plan, orders) if verify else []
    print("cuts", marks, round(perf_counter() - clock, 2), flush=True)
    keys = pairs[["group", "gate"]].to_numpy(np.int32)
    forms = []
    daily = []
    trades = []
    years = range(2019, 2022) if early else range(2022, 2027)
    with ga.prior() if early else ga.recent() as b:
        require(
            view.spec.equals(b.book) and np.array_equal(view.days, b.dates),
            "观察与实际日历或规则不同",
        )
        topics = basket.contexts(b)
        for year in years:
            start = max(0, b.stamp(str(year) + "0101") - 1)
            scores = ct.grid(
                keys,
                orders,
                view.enabled,
                b.picks,
                b.sold,
                b.opening,
                b.mark,
                start,
                b.size[1],
                np.asarray(WEIGHTS),
            ).reshape(-1, 4)
            stats = pd.DataFrame(scores, columns=bank.DAILY)
            stats[["n", "w"]] = stats[["n", "w"]].astype(int)
            stats["win"] = stats.w / stats.n.replace(0, np.nan)
            perf = utility.annotate(pd.concat([grid, stats], axis=1)).assign(begin=year)
            forms.append(perf)
            selected = np.unique(
                np.r_[
                    primary,
                    perf.nlargest(5, "combined").index,
                    np.random.default_rng(1638 + year).integers(0, len(grid), 6),
                ]
            )
            for key in selected:
                h, o = ct.verify(
                    b, orders, view.enabled, topics, perf.loc[key], start, b.size[1]
                )
                daily.append(h.assign(id=key, begin=year))
                if len(o):
                    trades.append(o.assign(id=key, begin=year))
            print(
                year,
                perf.iloc[0][["n", "w", "equity", "dd"]].to_dict(),
                len(daily),
                round(perf_counter() - clock, 2),
                flush=True,
            )
    table(path / "scores.parquet", pd.concat(forms, ignore_index=True))
    table(path / "daily.parquet", pd.concat(daily, ignore_index=True))
    table(path / "orders.parquet", pd.concat(trades, ignore_index=True))
    dump(
        path / "verified.json",
        dict(
            periods=list(years),
            primary=primary,
            steps=len(grid),
            checked=len(daily),
            dates=marks,
            files={
                k: digest(path / k)
                for k in (
                    "orders.parquet",
                    "daily.parquet",
                    "scores.parquet",
                    "updates.csv",
                    "layout.csv",
                    "schedule.npz",
                )
            },
        ),
    )
    print(
        "saved",
        len(grid),
        marks,
        len(daily),
        round(perf_counter() - clock, 2),
        flush=True,
    )


def main():
    init()
    c = argparse.ArgumentParser()
    c.add_argument("--early", action="store_true")
    opt = c.parse_args()
    run(opt.early)


if __name__ == "__main__":
    main()
