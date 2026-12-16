"""改变宽度的定义，重新训练条件与全部市场的观察账户。"""

from itertools import product
from time import perf_counter
import argparse
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    bank,
    basket,
    continuity as ct,
    period_bank as pb,
    prior_features as pf,
    regime as rg,
    regime_review as rr,
    smooth,
    utility,
    warmup,
)
from ..peers import load_panel
from ..settings import require
from .common import init, table, digest, dump

WIDTHS = (
    20,
    19,
    21,
    18,
    22,
    17,
    23,
    16,
    24,
    15,
    25,
    14,
    26,
    13,
    27,
    12,
    28,
    10,
    30,
    7,
    35,
    5,
    40,
    50,
    60,
)
LAGS = (0, 1)
DAYS = (1, 2, 3, 5)
BANDS = (0, -10, 10, -25, 25, -50, 50, -100, 100, -200, 200)
DENOM = ("合资格", "完整")
VOTES = (0, 5, 3, 6)
KEYS = (44232, 44233, 44236, 44665)
DEST = rg.DIR / "sensitivity"


def conditions(count, size, bands, lag, delta, extra):
    # 交易日用绝对下标，分子分母交叉乘为 int64。
    today = np.arange(extra - lag, count.shape[1] - lag)
    past = today - delta
    require(past.min() >= 0 and (size > 0).all(), "历史不足")
    x = count[:, today] * size[:, past] - count[:, past] * size[:, today]
    y = size[:, past] * size[:, today]
    return x[:, None, :] * 10000 > y[:, None, :] * np.asarray(bands)[None, :, None]


def measures(early, dates):
    p = pf.load()[0] if early else load_panel()[0]
    if not early:
        warmup.apply(p)
    end = p.pos[str(dates[-1])] + 1
    extra = max(LAGS) + max(DAYS)
    days = np.arange(p.pos[str(dates[0])] - extra, end)
    require(
        days[0] > max(WIDTHS)
        and np.array_equal(np.asarray(p.days)[days[extra:]], dates),
        "市场时点错误",
    )
    present = p.available[days] & p.bounded[days] & np.isfinite(p.ret[days])
    num = np.rint(np.nan_to_num(p.close[:end]) * 100).astype(np.int64)
    num *= np.rint(np.nan_to_num(p.factor[:end]) * 10000).astype(np.int64)
    agg = num.cumsum(axis=0)
    seen = (num > 0).cumsum(axis=0)
    n = np.empty((len(WIDTHS), len(days)), np.int64)
    m = np.empty_like(n)
    for index, width in enumerate(WIDTHS):
        valid = present & ((seen[days - 1] - seen[days - 1 - width]) == width)
        high = num[days] * width > agg[days - 1] - agg[days - 1 - width]
        n[index] = (valid & high).sum(axis=1)
        m[index] = valid.sum(axis=1)
    basic = np.broadcast_to(present.sum(axis=1), n.shape)
    require(np.max(n) < 100000 and np.min(n) >= 0 and np.all(n <= m), "宽度范围错误")
    return n, basic, m, extra


def catalog(early, source):
    counts, basic, complete, extra = measures(early, source[0])
    tables = []
    triggers = []
    for label, lag, past in product(DENOM, LAGS, DAYS):
        size = basic if label == DENOM[0] else complete
        test = conditions(counts, size, BANDS, lag, past, extra)
        for votes in VOTES:
            options = test if not votes else (test[:9].sum(axis=0) >= votes)[None, :]
            ws = WIDTHS if not votes else (0,)
            tables.extend(
                dict(
                    denominator=label, lag=lag, days=past, width=d, limit=k, votes=votes
                )
                for d, k in product(ws, BANDS)
            )
            triggers.append(options.reshape(-1, len(source[0])))
    mask = np.concatenate(triggers)
    require(
        np.array_equal(mask[0], source[2][:, source[1].index("宽度上升")]),
        "基准开关不同",
    )
    return pd.DataFrame(tables).rename_axis("variant").reset_index(), mask


@njit(cache=True)
def grades(nav, count, wins, prefix, points):
    result = np.full((len(points), len(nav)), -1.0e8)
    for k in range(len(points)):
        t = points[k]
        end = prefix + t + 1 if t else prefix
        start = end - 480
        for j in range(len(nav)):
            n = count[j, end - 1] - count[j, start - 1]
            if n <= 0:
                continue
            w = wins[j, end - 1] - wins[j, start - 1]
            base = nav[j, start - 1]
            high = base
            dd = 0.0
            for s in range(start, end):
                high = max(high, nav[j, s])
                dd = max(dd, 1.0 - nav[j, s] / high)
            result[k, j] = (
                np.log2(nav[j, end - 1] / base)
                + 10.0 * (w - 0.5 * n) / (n + 20.0)
                - 10.0 * dd
            )
    return result


@njit(cache=True)
def observe(sign, daily, opening, mark):
    size = len(daily[0][0])
    samples = len(sign)
    v = np.empty((3, size, samples), np.float64)
    n = np.empty((3, size, samples), np.int16)
    w = np.empty_like(n)
    for k in range(3):
        picks, sold = daily[k]
        for r in range(size):
            funds = 1.0
            units = 0.0
            held = -1
            sale = -1
            pending = False
            total = hits = 0
            for d in range(samples):
                if pending and sold[r, d - 1] >= 0:
                    held = picks[r, d - 1]
                    sale = sold[r, d - 1]
                    units = funds / opening[d, held]
                if sale == d:
                    value = units * opening[d, held]
                    total += 1
                    hits += int(value > funds * (1.0 + 1.0e-12))
                    funds = value
                    held = sale = -1
                v[k, r, d] = funds if held < 0 else units * mark[d, held]
                n[k, r, d] = total
                w[k, r, d] = hits
                pending = not sign[d] and held < 0 and picks[r, d] >= 0 and funds > 0
    return v, n, w


def pack(source):
    return (
        np.ascontiguousarray(np.asarray(source[3], dtype=np.int16)),
        source[4],
        source[5],
    )


@njit(cache=True)
def score(primary, secondary, pts, first, second):
    left = observe(primary, first[0], first[1], first[2])
    right = observe(secondary, second[0], second[1], second[2])
    prefix = len(primary)
    result = np.empty((3, len(pts), len(left[0][0])))
    for k in range(3):
        nav = np.concatenate((left[0][k], right[0][k] * left[0][k, :, -1:]), axis=1)
        count = np.concatenate((left[1][k], right[1][k] + left[1][k, :, -1:]), axis=1)
        wins = np.concatenate((left[2][k], right[2][k] + left[2][k, :, -1:]), axis=1)
        result[k] = grades(nav, count, wins, prefix, pts)
    return result


@njit(cache=True)
def blend(output, conditional, base, template, types, normal, signal, pts, hybrid):
    for opt in range(2):
        front = np.empty((len(pts), 1, len(template)))
        for d in range(len(pts)):
            for j in range(len(template)):
                a = base[0, d, j]
                b = base[1, d, j]
                c = base[2, d, j]
                first = min(a, b, c)
                if first < -1.0e7:
                    front[d, 0, j] = -1.0e8
                    continue
                x = conditional[0, d, j]
                y = conditional[1, d, j]
                z = conditional[2, d, j]
                if min(x, y, z) < -1.0e7:
                    x, y, z = a, b, c
                front[d, 0, j] = (x + y + z) / 3 if opt == 0 else min(x, y, z)
            for k in range(8):
                values = front[d, 0]
                mask = (template == k) & (values > -1.0e7)
                if mask.any():
                    center = np.median(values[mask])
                    values[mask] = 0.5 * (center + values[mask])
        rank = ct.choose(front, types, 0, -1.0e6, 0.25, False)
        tick = 0
        for t in range(len(signal)):
            if tick + 1 < len(pts) and pts[tick + 1] == t:
                tick += 1
            for seat in range(2):
                output[opt, seat, t] = (
                    normal[opt, seat, t] if signal[t] else rank[seat, tick]
                )
                hybrid[opt, seat, t] = rank[seat, tick]


@njit(cache=True, parallel=True)
def batch(old, signals, pts, f0, f1, f2, s0, s1, s2, base, template, types, normal):
    out = np.empty((len(signals), 2, 2, signals.shape[1]), np.int16)
    for i in prange(len(signals)):
        saved = np.empty_like(normal)
        values = score(old[i], signals[i], pts, (f0, f1, f2), (s0, s1, s2))
        blend(out[i], values, base, template, types, normal, signals[i], pts, saved)
    return out


def train(old, signals, pts, first, second, base, template, types, normal):
    return batch(old, signals, pts, *first, *second, base, template, types, normal)


def reference(view, prior, key):
    records = smooth.stitching(rg.shadow(prior, key), rg.shadow(view, key))
    pts = ct.slices(view[0], "每月", len(prior[0]))
    full = np.stack(
        [
            smooth.view(records, len(prior[0]) + (int(t) + 1 if t else 0), 480)
            for t in pts
        ],
        axis=1,
    )
    return full, pts


def ordinary(raw, template, types, pts, n):
    scores = []
    for v in (raw.mean(axis=0), raw.min(axis=0)):
        scores.append(
            rg.top(
                rg.regular(np.where(raw.min(axis=0) < -1.0e7, -1.0e8, v), template),
                types,
                0.25,
                pts,
                n,
            )
        )
    return np.array(scores)


def compile_inputs():
    old = rg.historical(True)
    current = rg.historical(False)
    controls, previous = catalog(True, old)
    layout, now = catalog(False, current)
    require(controls.equals(layout), "状态参数未对齐")
    settings = pd.read_csv(rg.guarded.DIR / "switch/technical/experts.csv")
    template = settings.template.to_numpy(np.int32)
    types = pd.factorize(settings.setup)[0].astype(np.int32)
    base, pts = reference(current, old, None)
    ref, _ = reference(current, old, (current[1].index("宽度上升"), False))
    trial = score(previous[0], now[0], pts, pack(old), pack(current))
    require(
        np.allclose(ref, trial, atol=1.0e-11, rtol=1.0e-11), "独立模拟的条件收益错误"
    )
    original = ordinary(base, template, types, pts, len(current[0]))
    primary = original.copy()
    backup = original.copy()
    blend(primary, trial, base, template, types, original, now[0], pts, backup)
    cfg, ref_order, flags, dates, stats = rr.params()
    require(
        np.array_equal(dates, current[0])
        and np.array_equal(primary, ref_order[cfg.loc[[44232, 44665], "group"]]),
        "主方案未对齐",
    )
    return (
        layout,
        previous,
        now,
        (pts, pack(old), pack(current), base, template, types, original),
        backup,
        flags,
        stats,
    )


def benchmark(now, previous, first, second):
    indices = np.arange(min(3, len(now)))
    samples = []
    for i in indices:
        for signals, view in ((now[i], second), (previous[i], first)):
            nav, c, w = observe(signals, *view)
            h, j = unpack(view, signals)
            for k in range(3):
                observed = bank.exposures(
                    j, h[k][0], h[k][1], view[1], view[2], 0, len(signals)
                )
                require(
                    all(
                        np.allclose(item[k], other, atol=1.0e-10, rtol=1.0e-10)
                        for item, other in zip((nav, c, w), observed, strict=True)
                    ),
                    "独立观察账户存在差异",
                )
            samples.append((int(i), len(signals)))
    return samples


def unpack(view, signals):
    ids = np.arange(len(view[0][0][0]), dtype=np.int32)
    return view[0], np.where(signals, -1, ids[:, None]).astype(np.int32)


def simulate(b, orders, arms, enabled, layout, stats, counts):
    output = []
    histories = []
    inputs = np.arange(len(layout))
    topics = basket.contexts(b)
    z = stats[stats.id.isin(KEYS)].set_index(["id", "begin"])
    checked = [
        0,
        *layout.index[
            (layout.votes == 5)
            & (layout.days == 1)
            & layout.limit.eq(0)
            & layout.lag.eq(0)
        ],
    ]
    for typ, arr in (("重学", orders), ("只改信号", arms)):
        for j, key in enumerate(KEYS):
            g = 1 if key == 44665 else 0
            gate = 0 if key == 44236 else 4
            share = 0.4 if key in (44233, 44665) else 0.5
            pairs = np.column_stack((inputs, np.full(len(layout), gate))).astype(
                np.int32
            )
            use = arr[:, g, :, :]
            for year in range(2022, 2027):
                start = max(0, b.stamp(str(year) + "0101") - 1)
                data = ct.grid(
                    pairs,
                    use,
                    enabled,
                    b.picks,
                    b.sold,
                    b.opening,
                    b.mark,
                    start,
                    b.size[1],
                    np.array([share]),
                )[:, 0]
                require(
                    np.allclose(
                        data[0],
                        z.loc[(key, year), bank.DAILY].to_numpy(float),
                        rtol=1.0e-10,
                        atol=1.0e-10,
                    ),
                    "原始参数下业绩错位",
                )
                frame = pd.DataFrame(data, columns=bank.DAILY)
                frame[["n", "w"]] = frame[["n", "w"]].astype(int)
                frame["win"] = frame.w / frame.n.replace(0, np.nan)
                rows = utility.annotate(pd.concat([layout, frame], axis=1)).assign(
                    id=key,
                    group=inputs,
                    gate=gate,
                    first=share,
                    mode=typ,
                    begin=year,
                    flips=counts,
                )
                output.append(rows)
                if j == 0:
                    for pick in checked:
                        h, _ = ct.verify(
                            b, use, enabled, topics, rows.loc[pick], start, b.size[1]
                        )
                        histories.append(
                            h.assign(id=key, variant=pick, mode=typ, begin=year)
                        )
    table(DEST / "scores.parquet", pd.concat(output, ignore_index=True))
    table(DEST / "daily.parquet", pd.concat(histories, ignore_index=True))
    print("exposures", len(output) * len(layout), len(histories), flush=True)


def run(limit):
    clock = perf_counter()
    layout, previous, now, params, other, active, stats = compile_inputs()
    print("defined", len(layout), round(perf_counter() - clock, 1), flush=True)
    if limit:
        layout = layout.iloc[:limit]
        previous = previous[:limit]
        now = now[:limit]
    samples = benchmark(now, previous, params[1], params[2])
    print("checked", samples, round(perf_counter() - clock, 1), flush=True)
    count = 0
    pieces = []
    for i in range(0, len(layout), 128):
        generated = train(previous[i : i + 128], now[i : i + 128], *params)
        pieces.append(generated)
        count += len(generated)
        print(count, len(layout), round(perf_counter() - clock, 1), flush=True)
    order = np.concatenate(pieces)
    fixed = np.where(now[:, None, None, :], params[-1], other)
    require(np.array_equal(order[0], fixed[0]), "标记变化")
    if limit:
        print("smoke", order.shape, flush=True)
        return
    table(DEST / "settings.csv", layout)
    np.savez_compressed(
        DEST / "schedule.npz",
        order=order,
        enabled=active,
        signals=now,
        history=previous,
    )
    with pb.assets(False) as b:
        simulate(b, order, fixed, active, layout, stats, (now != now[0]).sum(axis=1))
    dump(
        DEST / "audit.json",
        dict(
            settings=len(layout),
            strategies=len(KEYS),
            checks=len(samples),
            files={
                k: digest(DEST / k)
                for k in (
                    "settings.csv",
                    "daily.parquet",
                    "scores.parquet",
                    "schedule.npz",
                )
            },
        ),
    )


def main():
    init()
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    opt = parser.parse_args()
    run(opt.limit)


if __name__ == "__main__":
    main()
