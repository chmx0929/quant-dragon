"""月度方案的指数及同伴行情置换。按当日信息分组，不按成交结果抽样。"""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from time import perf_counter
import argparse
import gc

import numpy as np
import pandas as pd
from numba import njit
from . import (
    allocations,
    bank,
    basket,
    blend_grid as bg,
    confirm_menu as cm,
    consensus as cs,
    enriched,
    exits,
    guarded,
    lagged,
    panel,
    period_bank as pb,
    rank_slots as slots,
    recipes,
    roster,
    smooth,
    universal_links as ul,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = guarded.DIR / "month_shuffle"
SEED = 2026121600
KINDS = ("原始", "指数", "同伴", "一起")
MODES = ("priority", "agree", "clear", "backed")
YEARS = (2022, 2023, 2024, 2025, 2026)


def eligibility(a):
    return [
        m for i, (_, m) in enumerate(enriched.exclusions(a, "verified")) if 1 <= i <= 3
    ]


def features(b, q, rules):
    a = b.a
    x = panel.aligned(a, q, "priority")
    require(np.array_equal(x.index, q.index), "原始候选范围变化")
    profile = recipes.filters(x)[0]
    mask = np.column_stack([panel.basic(q, f) for f in MODES])
    mode = np.asarray(mask @ (1 << np.arange(4)), np.int8)
    tmpl = ul.axes(b.book)
    require(
        np.array_equal(
            tmpl[:, 0],
            np.tile(np.repeat(np.arange(18) * 9, 8), 4) + np.tile(tmpl[:8, 0], 72),
        )
        and np.array_equal(tmpl[:, 1:5], np.tile(tmpl[:8, 1:5], (72, 1)))
        and np.array_equal(tmpl[:, 5], np.repeat(np.arange(4), 144)),
        "技术池编码不符",
    )
    levels = tmpl[:8].copy()
    broad = x.assign(c_r1=-9999.0, c_r5=9999.0, companions=9999.0)
    shapes = recipes.shapes(broad)
    styles = np.zeros((len(x), 8), np.uint32)
    for tpl, (offset, grade, _, _, market, _) in enumerate(levels):
        allowed = profile[:, grade] & b.tags.gates[market, x.t.to_numpy() - a.begin]
        for h in range(18):
            styles[allowed & shapes[:, offset + 9 * h], tpl] |= np.uint32(1 << h)
    del shapes, broad
    require((styles != 0).any(axis=1).all(), "未经压缩的候选集合已变化")
    close = np.column_stack([~c[q.t, q.j] for c, _ in rules])
    stages = np.asarray(close @ (1 << np.arange(3)), np.int8)
    categories = q.t.to_numpy(np.int32) * 8 + stages
    order = np.argsort(categories, kind="stable").astype(np.int32)
    bounds = np.r_[0, np.flatnonzero(np.diff(categories[order])) + 1, len(q)].astype(
        np.int32
    )
    require(x.c_r1.dtype == np.float32 and x.c_r5.dtype == np.float32, "指数精度变化")

    def col(name, lo, hi):
        return x[name].fillna(0.0).clip(lo, hi).to_numpy(np.float64)

    strength = col("strong", 0, 1) - col("weak", 0, 1)
    pos, r = col("location", 0, 1), col("r1", -10, 10)
    fixed = np.column_stack(
        [
            r,
            col("r5", -15, 15),
            strength,
            -col("low20", 0, 25) + 3 * pos + col("lower", 0, 4),
            r + 0.25 * col("r5", -15, 15) + 2 * pos + strength,
            0.5 * col("body", -5, 5),
            4 * pos + 0.5 * r,
            2 * col("upper", 0, 3),
            5 * col("verified", 0, 1),
            4 * col("ratio", 0, 1),
            2 * (col("corr_best", 0, 1) + col("corr_second", 0, 1)),
        ]
    )
    trend = col("c_r5", -12, 12) + 0.20 * col("c_r20", -30, 30)
    gates = np.column_stack(
        [
            x.c_r1,
            x.c_r5,
            x.c_ma20,
            x.c_r20,
            x.same_ret if "same_ret" in x else x.companions,
            x.participation,
            x.r1,
            x.r5,
            x.r10,
            x.r20,
            x.weak,
            x.clear,
            x.theme_n,
        ]
    ).astype(np.float32)
    require(np.isfinite(gates[:, 4:6]).all(), "同伴行情空值")
    return SimpleNamespace(
        levels=levels,
        styles=styles,
        mode=mode,
        fixed=fixed,
        trend=trend,
        inputs=gates,
        stages=stages,
        order=order,
        bounds=bounds,
        t=q.t.to_numpy(np.int16) - a.begin,
        j=q.j.to_numpy(np.int16),
        k=q.k.to_numpy(np.int16),
        size=b.size,
        begin=a.begin,
    )


def liquidation(b, q, rules, v):
    a = b.a
    prices = exits.arrays(a)
    active = b.book.iloc[:8]
    args = exits.spec_array(exits.grid().iloc[active.sell])
    require(
        np.array_equal(args[:, 4], [0, 0, 0, 512, 64, 0, 0, 0])
        and args[3, 0] == 4
        and np.all(args[3, 1:4] == 0)
        and np.all(args[:, 5] == 0),
        "依赖类别的卖点有变化",
    )
    gap = prices.quotes.gap[q.t + 1, q.j]
    thresholds = np.asarray(recipes.GAPS)[active.cap]
    overnight = np.column_stack([~o[q.t + 1, q.j] for _, o in rules])
    can = np.where(
        gap[:, None] < thresholds[None, :],
        (overnight @ (1 << np.arange(3)))[:, None],
        0,
    ).astype(np.uint8)
    valid = np.any(can > 0, axis=1) & (q.t.to_numpy() + 1 < a.stop)
    t = q.t.to_numpy()[valid]
    j = q.j.to_numpy()[valid]
    no = np.full(len(j), -1, np.int32)
    ids = np.column_stack([t, j, no, no])
    sold = exits.dates(ids, args, prices.state)
    require((sold >= t[:, None] + 2).all(), "当日卖出")
    bad = a.p.delisted[a.stop - 1, j]
    require(not (sold[bad] >= a.stop).any(), "退市前无法卖出")
    v.offers = prices.state[13][a.begin :] - a.begin
    v.sale = np.full(can.shape, -1, np.int16)
    v.sale[valid] = sold - a.begin
    v.allowed = can
    v.fade = np.asarray((prices.state[11][a.begin : a.stop] & 512) != 0)
    v.opening = b.opening
    v.mark = b.mark
    return v


@njit(cache=True, nogil=True)
def permute(n, order, bounds, seed):
    np.random.seed(seed)
    ids = order.copy()
    for i in range(len(bounds) - 1):
        start = bounds[i]
        for j in range(bounds[i + 1] - 1, start, -1):
            k = np.random.randint(start, j + 1)
            ids[j], ids[k] = ids[k], ids[j]
    ans = np.empty(n, np.int32)
    ans[order] = ids
    return ans


@njit(cache=True, inline="always")
def filters(tpl, i, u, p, a):
    if tpl == 3:
        return a[p, 4] > 0 and a[p, 5] >= 0.5
    if tpl == 5:
        return a[u, 0] < 0 and a[u, 3] > 0
    if tpl == 4:
        return a[u, 1] >= 3 and a[u, 2] > 0
    if tpl == 6:
        return a[p, 4] >= -0.5 and a[i, 10] == 0
    if tpl == 7:
        return a[i, 11] == 1 and a[i, 12] >= 2 and a[p, 4] > 0
    return tpl == 0


@njit(cache=True, inline="always")
def points(rule, i, u, p, f, trend, a):
    other = min(6.0, max(-6.0, float(a[p, 4])))
    tr = trend[u]
    lead = f[i, 0]
    strength = f[i, 2]
    if rule == 0:
        return tr - 0.7 * lead + 0.2 * f[i, 1] + 3 * strength
    if rule == 1:
        return f[i, 3] + other
    if rule == 2:
        return f[i, 4] + 0.7 * other
    if rule == 3:
        return other - lead + tr * 0.35 + 0.5 * strength + f[i, 5]
    if rule == 5:
        return f[i, 6] + other * 0.8 + tr * 0.25 - f[i, 7]
    return 0.35 * tr + other + 2 * strength + f[i, 8] + f[i, 9] + f[i, 10]


@njit(cache=True, inline="always")
def residual(bits, offset, i, u, p, a):
    h = offset % 3
    w = offset // 3
    rs = np.float32(a[i, 6] - a[u, 0])
    if not rs > 1 + h:
        bits &= ~(1 << 10)
    if not (
        a[p, 4] > np.float32(1 + h * 0.8)
        and a[i, 7 + w] < np.float32(a[u, 1] + np.float32(1.0))
    ):
        bits &= ~(1 << 11)
    if not (a[u, 0] < -0.5 and rs >= 2 + h):
        bits &= ~(1 << 15)
    return bits


@njit(cache=True, nogil=True)
def leaders(size, t, levels, styles, mode, stages, fixed, trend, inputs, mapped, kind):
    blank = np.full((3, *size), -1, np.int32)
    high = np.empty((3, size[0]), np.float32)
    previous = -1
    for i in range(len(t)):
        if stages[i] == 0:
            continue
        d = t[i]
        if previous != d:
            previous = d
            high[:, :] = -np.inf
        u = mapped[i] if kind & 1 else i
        p = mapped[i] if kind & 2 else i
        for tpl in range(8):
            bits = int(styles[i, tpl])
            if bits == 0 or not filters(levels[tpl, 2], i, u, p, inputs):
                continue
            bits = residual(bits, levels[tpl, 0], i, u, p, inputs)
            if bits == 0:
                continue
            score = np.float32(points(levels[tpl, 3], i, u, p, fixed, trend, inputs))
            base = tpl
            while bits > 0:
                if bits & 1:
                    for g in range(4):
                        if mode[i] & (1 << g):
                            z = base + g * 144
                            for r in range(3):
                                if (stages[i] & (1 << r)) and score > high[r, z]:
                                    high[r, z] = score
                                    blank[r, z, d] = i
                bits >>= 1
                base += 8
    return blank


@njit(cache=True, nogil=True)
def execute(ids, j, k, sale, allowed, offers, fade, mapped, kind):
    picks = np.full(ids.shape, -1, np.int16)
    sold = np.full(ids.shape, -1, np.int16)
    n = ids.shape[2]
    for g in range(3):
        for m in range(ids.shape[1]):
            tpl = m % 8
            for t in range(n):
                i = ids[g, m, t]
                if i < 0:
                    continue
                picks[g, m, t] = j[i]
                if not (allowed[i, tpl] & (1 << g)):
                    continue
                day = sale[i, tpl]
                if tpl == 3:
                    topic = k[mapped[i]] if kind & 1 else k[i]
                    for d in range(t + 1, min(n, t + 5)):
                        if fade[d, topic]:
                            day = offers[d + 1, j[i]]
                            break
                sold[g, m, t] = day
    return picks, sold


def accounts(v, mapping, kind):
    ids = leaders(
        v.size,
        v.t,
        v.levels,
        v.styles,
        v.mode,
        v.stages,
        v.fixed,
        v.trend,
        v.inputs,
        mapping,
        kind,
    )
    return execute(ids, v.j, v.k, v.sale, v.allowed, v.offers, v.fade, mapping, kind)


@njit(cache=True, nogil=True)
def observe(previous, picks, sold, opening, mark, ends):
    k, n = picks.shape
    prefix = previous[0].shape[1]
    score = np.empty((len(ends), k), np.float64)
    wealth = np.empty(prefix + n, np.float64)
    closed = np.empty((k, prefix + n), np.int16)
    wins = np.empty_like(closed)
    route = np.zeros(n, np.int32)
    for i in range(k):
        route[:] = i
        day = bank.shadow(route, picks, sold, opening, mark, 0, n)
        wealth[:prefix] = previous[0][i]
        closed[i, :prefix] = previous[1][i]
        wins[i, :prefix] = previous[2][i]
        count = closed[i, prefix - 1]
        hits = wins[i, prefix - 1]
        base = wealth[prefix - 1]
        for t in range(n):
            count += int(day[t, 3])
            closed[i, prefix + t] = count
            wins[i, prefix + t] = hits + int(day[t, 5])
            wealth[prefix + t] = day[t, 0] * base
        for g in range(len(ends)):
            right = prefix + ends[g]
            left = right - 480
            num = closed[i, right - 1] - closed[i, left - 1]
            won = wins[i, right - 1] - wins[i, left - 1]
            if not num:
                score[g, i] = -1e8
                continue
            high = wealth[left - 1]
            dd = 0.0
            for t in range(left, right):
                high = max(high, wealth[t])
                if high > 0:
                    dd = max(dd, 1.0 - wealth[t] / high)
            ratio = (
                wealth[right - 1] / wealth[left - 1] if wealth[left - 1] > 0 else 0.0
            )
            score[g, i] = (
                np.log2(max(ratio, 1e-150))
                + 10.0 * (won - 0.5 * num) / (num + 20.0)
                - 10.0 * dd
                if ratio > 0
                else -1e8
            )
    return score, closed, wins


@njit(cache=True, nogil=True)
def blend(matrix, month, n):
    daily = np.full((2, n), -1, np.int16)
    temp = np.empty(72, np.float64)
    mixed = np.empty(576, np.float64)
    for j in range(len(month)):
        for u in range(8):
            h = 0
            for i in range(u, 576, 8):
                if min(matrix[0, j, i], matrix[1, j, i], matrix[2, j, i]) <= -1e7:
                    mixed[i] = -1e8
                    continue
                mixed[i] = (matrix[0, j, i] + matrix[1, j, i] + matrix[2, j, i]) / 3.0
                temp[h] = mixed[i]
                h += 1
            if h:
                median = np.median(temp[:h])
                for i in range(u, 576, 8):
                    if mixed[i] > -1e7:
                        mixed[i] = 0.5 * (mixed[i] + median)
        right = month[j + 1] if j + 1 < len(month) else n
        first = np.argmax(mixed)
        if mixed[first] > -1e7:
            daily[0, month[j] : right] = first
            for i in range(len(mixed)):
                if (i // 8) % 18 == (first // 8) % 18:
                    mixed[i] = -1e8
            second = np.argmax(mixed)
            if mixed[second] > -1e7:
                daily[1, month[j] : right] = second
    return daily


def learning(v, picks, sold):
    scores = np.empty((3, len(v.month), 576), np.float64)
    for g in range(3):
        z, c, h = observe(v.past[g], picks[g], sold[g], v.opening, v.mark, v.ends)
        if g == 1:
            enabled = np.ascontiguousarray(
                roster.observer(c, h, 7, 4, 1)[:, -v.size[1] :]
            )
        scores[g] = z
    return blend(scores, v.month, v.size[1]), enabled


def combined(v, picks, sold, order, enabled, first):
    rank, names, sales, keys = slots.views(order, enabled, picks, sold, picks)
    return basket.simulate(
        rank,
        rank[0],
        2,
        2,
        False,
        names,
        keys,
        sales,
        v.opening,
        v.mark,
        first,
        v.size[1],
    )[:3]


def configure(b, v):
    v.past = [pb.observations(True, h) for h in (1, 2, 3)]
    v.month = np.r_[0, cs.calendar(b.dates, "每月", warmed=True)]
    v.ends = np.r_[0, v.month[1:] + 1]
    v.starts = [max(0, b.stamp(str(y) + "0101") - 1) for y in YEARS]
    v.row = pd.read_csv(smooth.directory(False) / "layout.csv").iloc[510]
    require(
        v.row.id == 510
        and v.row.group == 7
        and v.row.gate == 4
        and v.row.window == 480
        and v.row.design == 0
        and v.past[0][0].shape[1] > 480,
        "月度规则定义已变",
    )
    with np.load(smooth.directory(False) / "schedule.npz") as src:
        v.order = src["order"][v.row.group, :2].copy()
        v.enabled = src["enabled"][v.row.gate].copy()
    return v


def assigned(q, mapping, kind):
    data = q.copy()
    if kind & 1:
        data["k"] = q.k.to_numpy()[mapping]
    if kind & 2:
        for name in ("same_ret", "same_up"):
            data[name] = q[name].to_numpy()[mapping]
    return data


def validate(b, q, v, rules, kind):
    from . import rolling

    mapping = permute(len(q), v.order_index, v.bounds, SEED + 1)
    require(
        np.array_equal(np.sort(mapping), np.arange(len(q)))
        and np.array_equal(q.t.to_numpy()[mapping], q.t)
        and np.array_equal(v.stages[mapping], v.stages),
        "置换跨日或借用其他风险分组",
    )
    labels = assigned(q, mapping, kind)
    picks, sold = accounts(v, mapping, kind)
    order, enabled = learning(v, picks, sold)
    if kind == 0:
        require(
            np.array_equal(order, v.order) and np.array_equal(enabled, v.enabled),
            "原始月度时点不符",
        )
    data = []
    for g in (0, 2, 1):
        with cm.reassign(b, labels, *rules[g]) as current:
            if kind == 0:
                with np.load(
                    slots.source("verified/" + str(g + 1)) / "execution.npz"
                ) as src:
                    require(
                        np.array_equal(current.picks, src["picks"])
                        and np.array_equal(current.sold, src["sold"]),
                        "原始信号复算不符",
                    )
            for what, x, y in [
                ("入场", current.picks, picks[g]),
                ("退出", current.sold, sold[g]),
            ]:
                bad = np.argwhere(x != y)
                if len(bad):
                    i, t = bad[0]
                    raise AssertionError(
                        (what, kind, g, len(bad), bad[:3], x[i, t], y[i, t])
                    )
            data.append(allocations.series(current))
            if g != 1:
                continue
            prefix = v.past[0][0].shape[1]
            mixed = smooth.stitching(v.past, [data[0], data[2], data[1]])
            require(
                np.array_equal(
                    enabled, roster.observer(*mixed[1][1:], 7, 4, 1)[:, prefix:]
                ),
                "暂停状态不符",
            )
            expected = []
            for end in v.ends:
                observed = smooth.view(mixed, prefix + end, 480)
                grades = smooth.regularize(
                    smooth.scores(observed), b.book.template.to_numpy()
                )
                expected.append(
                    smooth.picks(grades, pd.factorize(b.book.setup)[0])[7, :2]
                )
            require(
                np.array_equal(np.stack(expected).T, order[:, v.month]),
                "名单与全量计算不符",
            )
            topics = basket.contexts(current)
            ref = (
                pd.read_parquet(smooth.directory(False) / "scores.parquet")
                .query("id==510")
                .set_index("begin")
            )
            for method, (rank, flag) in enumerate(
                ((order, enabled), (v.order, v.enabled))
            ):
                for y, t in zip(YEARS, v.starts, strict=True):
                    day, _ = slots.verify(
                        current, rank, flag, topics, v.row, t, v.size[1]
                    )
                    nav, n, w = combined(v, picks[1], sold[1], rank, flag, t)
                    require(
                        np.array_equal(day.nav, nav)
                        and np.array_equal(day.n, n)
                        and np.array_equal(day.w, w),
                        "组合不符",
                    )
                    if kind == 0:
                        actual = rolling.stats(nav, n, w, 0, len(nav))
                        require(
                            np.allclose(
                                actual,
                                ref.loc[y, bank.DAILY].to_numpy(float),
                                rtol=1e-11,
                                atol=1e-11,
                            ),
                            "既有净值不符",
                        )
    print(
        "paired",
        kind,
        int((v.order[:, v.month] != order[:, v.month]).sum()),
        flush=True,
    )


def run_one(v, seed):
    from . import rolling

    result = []
    mapping = permute(len(v.t), v.order_index, v.bounds, SEED + seed)
    for kind in (1, 2, 3) if seed else (0,):
        picks, sold = accounts(v, mapping, kind)
        rank, flag = learning(v, picks, sold)
        change = int((v.order[:, v.month] != rank[:, v.month]).sum())
        for method, (order, enabled) in enumerate(((rank, flag), (v.order, v.enabled))):
            for y, t in zip(YEARS, v.starts, strict=True):
                nav, count, wins = combined(v, picks[1], sold[1], order, enabled, t)
                result.append(
                    (
                        seed,
                        KINDS[kind],
                        method,
                        y,
                        change,
                        *rolling.stats(nav, count, wins, 0, len(nav)),
                    )
                )
    return result


def describe(data):
    out = []
    for key, z in data[data.trial > 0].groupby(["inputs", "fixed", "begin"]):
        part, method, y = key
        real = data[
            (data.trial == 0) & (data.fixed == method) & (data.begin == y)
        ].iloc[0]
        for feature in ["combined", "win", "equity", "dd"]:
            values = z[feature].to_numpy()
            sign = -1 if feature == "dd" else 1
            out.append(
                dict(
                    inputs=part,
                    fixed=method,
                    begin=y,
                    metric=feature,
                    observed=real[feature],
                    median=np.median(values),
                    q05=np.quantile(values, 0.05),
                    q95=np.quantile(values, 0.95),
                    better=np.mean((real[feature] - values) * sign > 1e-10),
                    tie=np.mean(np.abs(real[feature] - values) <= 1e-10),
                    changes=z.changes.mean(),
                    runs=len(z),
                )
            )
    return pd.DataFrame(out)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=1000)
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--test", action="store_true")
    opt = parser.parse_args()
    init()
    tic = perf_counter()
    with bg.active("lagged"):
        b = bank.restore("technical")
        q = ul.get()
        rules = eligibility(b.a)
        with lagged.alternate(b.a):
            v = features(b, q, rules)
            v.order_index = v.order
            liquidation(b, q, rules, v)
            configure(b, v)
            print(
                "built",
                len(q),
                len(v.bounds) - 1,
                round(perf_counter() - tic, 2),
                flush=True,
            )
            for kind in range(1 if opt.test else 4):
                validate(b, q, v, rules, kind)
                gc.collect()
                print("verified", kind, round(perf_counter() - tic, 2), flush=True)
    del b, q, rules
    gc.collect()
    folder = DIR / "smoke" if opt.test else DIR
    folder.mkdir(exist_ok=True, parents=True)
    rows = run_one(v, 0)
    with ThreadPoolExecutor(max_workers=opt.workers) as pool:
        for seed, part in enumerate(
            pool.map(lambda s: run_one(v, s), range(1, opt.trials + 1)), start=1
        ):
            rows.extend(part)
            if seed % 20 == 0 or seed == opt.trials:
                print("random", seed, round(perf_counter() - tic, 1), flush=True)
                d = pd.DataFrame(
                    rows,
                    columns=[
                        "trial",
                        "inputs",
                        "fixed",
                        "begin",
                        "changes",
                        *bank.DAILY,
                    ],
                )
                d["win"] = d.w / d.n
                d = utility.annotate(d)
                table(folder / "results.parquet", d)
    z = describe(d)
    table(folder / "summary.csv", z)
    dump(
        folder / "audit.json",
        dict(
            seed=SEED,
            simulations=opt.trials,
            first_checked=not opt.test,
            digest=digest(folder / "results.parquet"),
            seconds=perf_counter() - tic,
        ),
    )
    print(
        z.query("metric=='combined' and fixed==0")[
            ["inputs", "begin", "observed", "median", "better"]
        ]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


if __name__ == "__main__":
    main()
