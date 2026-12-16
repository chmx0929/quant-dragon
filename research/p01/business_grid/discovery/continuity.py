"""用历史分数决定空位和换序。规则状态不因账户重启而丢失，仓位由收盘信号决定。"""

from itertools import product
from time import perf_counter
import argparse
import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    bank,
    basket,
    consensus,
    guarded,
    period_bank as pb,
    rank_slots as slots,
    rolling,
    smooth,
    smooth_review,
    utility,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = guarded.DIR / "continuity"
WIDTHS = (480, 360, 600, -1)
CYCLES = ("每月", "每季")
SHRINK = (0.5, 0.375, 0.625)
MEAN = ("等权", "最弱", "确认期限")
THRESHOLDS = (
    ("收缩", 0.0),
    ("不限", -1e6),
    ("收缩", -0.25),
    ("收缩", -0.5),
    ("收缩", -1.0),
    ("收缩", 0.25),
    ("实得", 0.0),
    ("实得", 0.5),
    ("实得", 1.0),
    ("最低", 0.0),
    ("最低", 0.5),
    ("最低", 1.0),
)
MARGINS = (0.25, 0.0, 0.1, 0.5, 1.0)
GATES = (4, 1, 0)
WEIGHTS = (0.5, 0.4, 0.6, 1.0)


def layout():
    rules = pd.DataFrame(
        product(CYCLES, WIDTHS, MEAN, SHRINK),
        columns=["cycle", "window", "basis", "shrink"],
    )
    cut = pd.DataFrame(THRESHOLDS, columns=["criterion", "floor"])
    options = pd.DataFrame(
        product(MARGINS, (False, True)), columns=["margin", "retain"]
    )
    plan = (
        rules.merge(cut, how="cross")
        .merge(options, how="cross")
        .rename_axis("group")
        .reset_index()
    )
    groups = plan.merge(pd.DataFrame({"gate": GATES}), how="cross")
    settings = groups.merge(pd.DataFrame({"first": WEIGHTS}), how="cross")
    settings = (
        settings[~(settings.retain & (settings["first"] == 1.0))]
        .reset_index(drop=True)
        .rename_axis("id")
        .reset_index()
    )
    root = plan.iloc[: len(cut) * len(options)]
    active = root.loc[
        (~root.retain)
        & (root.margin.isin([0.0, 0.25]))
        & ((root.criterion == "不限") | ((root.criterion == "收缩") & root.floor.eq(0)))
    ]
    primary = settings.index[
        settings.group.isin(active.group)
        & (settings.gate == 4)
        & (settings["first"] == 0.5)
    ].tolist()
    require(len(primary) == 4 and primary[0] == 0, "换序对照组不齐")
    return rules, plan, groups, settings, primary


def slices(dates, cycle, prefix):
    cal = consensus.calendar(dates, cycle, warmed=bool(prefix))
    return np.r_[0, cal] if prefix else cal


def records(bundle, dates, prefix, partial=None):
    end_date = len(dates) if partial is None else partial
    out = {}
    for t in slices(dates, "每月", prefix):
        if t >= end_date:
            break
        stop = prefix + (int(t) + 1 if t else 0)
        allscores = {
            k: smooth.view(bundle, stop, min(k, stop))
            for k in (240, 360, 480, 600, 720)
        }
        mix = np.stack([allscores[k] for k in (240, 480, 720)])
        allscores[-1] = mix.mean(axis=0)
        allscores[-1][(mix <= -1e7).any(axis=0)] = -1e8
        out[int(t)] = allscores
    return out


def scores(raw, template, points, rule):
    book = []
    pos = smooth.BASES.index(rule.basis)
    at = pos * len(smooth.SHRINK) + smooth.SHRINK.index(rule.shrink)
    for t in points:
        items = raw[t][rule.window]
        values = smooth.scores(items)
        combined = smooth.regularize(values, template)[at]
        book.append(np.stack([combined, values[pos], values[0]]))
    return np.asarray(book)


@njit(cache=True)
def choose(values, types, threshold, lower, bonus, fixed):
    choice = np.full((2, len(values)), -1, np.int16)
    for j in range(len(values)):
        prior = choice[0, j - 1] if j else -1
        recent = choice[1, j - 1] if j else -1
        for slot in range(2):
            winner = -1
            best = -1e7
            for k in range(values.shape[2]):
                if slot == 1 and choice[0, j] >= 0 and types[k] == types[choice[0, j]]:
                    continue
                if values[j, 0, k] <= -1e7 or values[j, threshold, k] < lower:
                    continue
                s = values[j, 0, k]
                if k == prior or k == recent:
                    s += bonus
                if s > best:
                    best = s
                    winner = k
            choice[slot, j] = winner
        if fixed and (
            (prior >= 0 and choice[1, j] == prior)
            or (recent >= 0 and choice[0, j] == recent)
        ):
            choice[0, j], choice[1, j] = choice[1, j], choice[0, j]
    return choice


def planned(b, bundle, prefix, partial=None):
    raw = records(bundle, b.dates, prefix, partial)
    rules, plan, _, _, _ = layout()
    end = len(b.dates) if partial is None else partial
    orders = np.full((len(plan), 2, end), -1, np.int16)
    types = pd.factorize(b.book.setup)[0]
    template = b.book.template.to_numpy()
    stride = len(plan) // len(rules)
    settings = plan.iloc[:stride]
    rows = list(settings.itertuples())
    fields = {"收缩": 0, "不限": 0, "实得": 1, "最低": 2}
    for rule in rules.itertuples():
        pts = slices(b.dates, rule.cycle, prefix)
        pts = pts[pts < end]
        if not len(pts):
            continue
        book = scores(raw, template, pts, rule)
        spans = np.diff(np.r_[pts, end])
        for j, cfg in enumerate(rows):
            results = choose(
                book, types, fields[cfg.criterion], cfg.floor, cfg.margin, cfg.retain
            )
            orders[rule.Index * stride + j, :, pts[0] :] = np.repeat(
                results, spans, axis=1
            )
    return orders


@njit(cache=True)
def two(order, enabled, picks, sold, opening, mark, start, end, first_only):
    n = end - start
    opening_day = np.full(2, -1, np.int32)
    positions = np.full(2, -1, np.int32)
    previous = np.full(2, -1, np.int32)
    units = np.zeros(2)
    accounts = np.ones(2)
    held = np.empty((2, n), np.float64)
    count = np.empty(n, np.int16)
    positive = np.empty(n, np.int16)
    hits = closed = 0
    for t in range(start, end):
        at = t - start
        for k in range(2):
            r = previous[k]
            if r >= 0 and sold[r, t - 1] >= 0:
                j = picks[r, t - 1]
                positions[k] = j
                units[k] = accounts[k] / opening[t, j]
                opening_day[k] = sold[r, t - 1]
            previous[k] = -1
            if opening_day[k] == t:
                value = units[k] * opening[t, positions[k]]
                hits += int(value > accounts[k] * (1.0 + 1e-12))
                closed += 1
                accounts[k] = value
                opening_day[k] = positions[k] = -1
            held[k, at] = (
                accounts[k] if positions[k] < 0 else units[k] * mark[t, positions[k]]
            )
        count[at] = closed
        positive[at] = hits
        used = -1
        for k in range(1 if first_only else 2):
            r = order[k, t]
            if r < 0 or positions[k] >= 0 or accounts[k] <= 0 or not enabled[r, t]:
                continue
            j = picks[r, t]
            if j < 0 or j == used or j == positions[1 - k]:
                continue
            previous[k] = r
            used = j
    return held, count, positive


@njit(cache=True, parallel=True)
def grid(groups, order, enabled, picks, sold, opening, mark, first, stop, weights):
    result = np.empty((len(groups), len(weights), 4))
    for i in prange(len(groups)):
        k, g = groups[i]
        held, n, w = two(
            order[k], enabled[g], picks, sold, opening, mark, first, stop, False
        )
        for j in range(len(weights)):
            if weights[j] == 1.0:
                one, closed, won = two(
                    order[k], enabled[g], picks, sold, opening, mark, first, stop, True
                )
                v = rolling.stats(one[0], closed, won, 0, stop - first)
            else:
                wealth = weights[j] * held[0] + (1.0 - weights[j]) * held[1]
                v = rolling.stats(wealth, n, w, 0, stop - first)
            result[i, j, 0], result[i, j, 1], result[i, j, 2], result[i, j, 3] = v
    return result


def verify(b, order, flags, topics, row, start, stop):
    single = row["first"] == 1.0
    current = order[int(row.group), : 1 if single else 2]
    cfg = pd.Series(dict(width=len(current), seats=len(current), kind=2, themes=False))
    enabled = flags[int(row.gate)]
    h, o = slots.verify(b, current, enabled, topics, cfg, start, stop)
    curve, n, w = two(
        order[int(row.group)],
        enabled,
        b.picks,
        b.sold,
        b.opening,
        b.mark,
        start,
        stop,
        single,
    )
    require(
        np.array_equal(h.n, n)
        and np.array_equal(h.w, w)
        and np.allclose(h.slot_0, curve[0], rtol=1e-11, atol=1e-11)
        and (single or np.allclose(h.slot_1, curve[1], rtol=1e-11, atol=1e-11)),
        "仓位流水不符",
    )
    weight = row["first"]
    if not single:
        h["nav"] = weight * h.slot_0 + (1.0 - weight) * h.slot_1
    actual = rolling.stats(h.nav.to_numpy(), n, w, 0, stop - start)
    require(
        np.allclose(actual, row[bank.DAILY].to_numpy(float), rtol=1e-10, atol=1e-10),
        "账户统计不符",
    )
    return h, o


def chronology(b, bundle, prefix, orders, settings, ids):
    rows = []
    for key in ids:
        info = settings.loc[key]
        points = slices(b.dates, info.cycle, prefix)
        status = []
        for j, i in enumerate(points):
            end = prefix + (i + 1 if i else 0)
            stop = points[j + 1] if j + 1 < len(points) else len(b.dates)
            width = min(info.window, end)
            data = np.stack(
                [smooth_review.normalized(y, end - width, end) for y in bundle]
            )
            score = pd.DataFrame(
                {
                    "rule": b.book.index,
                    "setup": b.book.setup,
                    "template": b.book.template,
                    "raw": data.mean(axis=0),
                }
            )
            score["median"] = score.groupby("template").raw.transform("median")
            score["grade"] = (score.raw + score["median"]) * 0.5
            score["prior"] = score.rule.isin(status)
            score["with_bonus"] = score.grade + info.margin * score.prior.astype(float)
            selected = (
                score[score.grade >= info.floor]
                .sort_values(["with_bonus", "rule"], ascending=[False, True])
                .drop_duplicates("setup")
                .head(2)
            )
            status = selected.rule.tolist()
            stored = orders[info.group, :, i:stop]
            compare = np.array(status + [-1] * (2 - len(status)), dtype=np.int16)
            require((stored == compare[:, None]).all(), "名单延续时点不符")
            frame = selected.assign(
                seat=np.arange(len(selected)), id=key, signal=b.dates[i], width=width
            )
            if len(frame) < 2:
                extra = pd.DataFrame(
                    [
                        dict(seat=k, id=key, signal=b.dates[i], rule=-1, width=width)
                        for k in range(len(frame), 2)
                    ]
                )
                frame = pd.concat([frame, extra], ignore_index=True)
            rows.append(frame)
    return pd.concat(rows, ignore_index=True)


def run(early):
    tic = perf_counter()
    path = DIR / ("past" if early else "recent")
    path.mkdir(parents=True, exist_ok=True)
    previous = None if early else [pb.observations(True, i) for i in (1, 2, 3)]
    current = [pb.observations(early, i) for i in (1, 2, 3)]
    prefix = 0 if early else previous[0][0].shape[1]
    bundle = smooth.stitching(previous, current)
    _, _, groups, settings, primary = layout()
    table(path / "layout.csv", settings)
    specs = groups[["group", "gate"]].to_numpy(np.int32)
    keep = np.repeat((~groups.retain).to_numpy()[:, None], len(WEIGHTS), axis=1)
    keep[:, :-1] = True
    summary = []
    trades = []
    curves = []
    with pb.assets(early) as b:
        topics = basket.contexts(b)
        orders = planned(b, bundle, prefix)
        flags = smooth.flags(bundle, prefix)
        with np.load(smooth.directory(early) / "schedule.npz") as ref:
            require(
                np.array_equal(
                    orders[settings.loc[primary[-1], "group"]], ref["order"][7, :2]
                )
                and np.array_equal(flags, ref["enabled"]),
                "无延续对照不等于 s510",
            )
        np.savez_compressed(
            path / "schedule.npz", order=orders, enabled=flags, days=b.dates
        )
        details = chronology(b, bundle, prefix, orders, settings, primary)
        table(path / "record.csv", details)
        print(
            "built",
            early,
            len(settings),
            primary,
            round(perf_counter() - tic, 1),
            flush=True,
        )
        reference = (
            pd.read_parquet(smooth.directory(early) / "scores.parquet")
            .query("id==510")
            .set_index("begin")
        )
        for year in range(2018, 2022) if early else range(2022, 2027):
            start = max(0, b.stamp(str(year) + "0101") - 1)
            score = grid(
                specs,
                orders,
                flags,
                b.picks,
                b.sold,
                b.opening,
                b.mark,
                start,
                b.size[1],
                np.asarray(WEIGHTS),
            )[keep]
            stats = pd.DataFrame(score, columns=bank.DAILY)
            stats[["n", "w"]] = stats[["n", "w"]].astype(int)
            stats["win"] = stats.w / stats.n.replace(0, np.nan)
            perf = utility.annotate(pd.concat([settings, stats], axis=1)).assign(
                begin=year
            )
            require(
                np.allclose(
                    reference.loc[year, bank.DAILY].to_numpy(float),
                    score[primary[-1]],
                    atol=1e-10,
                    rtol=1e-10,
                ),
                "原月度基准差异",
            )
            chosen = np.unique(
                [
                    *primary,
                    *perf.combined.nlargest(3).index,
                    *np.random.default_rng(year + 634).integers(0, len(perf), 5),
                ]
            )
            for i in chosen:
                h, o = verify(b, orders, flags, topics, perf.loc[i], start, b.size[1])
                curves.append(h.assign(id=i, begin=year))
                if len(o):
                    trades.append(o.assign(id=i, begin=year))
            summary.append(perf)
            print(
                year,
                score[primary].round(4).tolist(),
                round(perf_counter() - tic, 1),
                flush=True,
            )
        cuts = []
        for when in np.r_[slices(b.dates, "每年", prefix), b.size[1] - 19]:
            end = int(when) + 1
            short = [tuple(x[:, : prefix + end] for x in a) for a in bundle]
            require(
                np.array_equal(orders[:, :, :end], planned(b, short, prefix, end))
                and np.array_equal(smooth.flags(short, prefix), flags[:, :, :end]),
                "未来数据改变换序",
            )
            cuts.append(str(b.dates[when]))
    table(path / "scores.parquet", pd.concat(summary, ignore_index=True))
    table(path / "orders.parquet", pd.concat(trades, ignore_index=True))
    table(path / "daily.parquet", pd.concat(curves, ignore_index=True))
    dump(
        path / "audit.json",
        dict(
            primary=primary,
            cutoffs=cuts,
            scheduled=len(settings),
            files={
                f.name: digest(f)
                for f in path.iterdir()
                if f.suffix in (".parquet", ".csv", ".npz")
            },
        ),
    )
    print(
        "verified", early, len(curves), cuts, round(perf_counter() - tic, 1), flush=True
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--early", action="store_true")
    opt = cli.parse_args()
    init()
    run(opt.early)


if __name__ == "__main__":
    main()
