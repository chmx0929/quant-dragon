"""每日切换门槛、确认次数和持久区间。各日只更新一次状态。"""

import argparse
from itertools import product
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    bank,
    line_verify as lv,
    nested,
    pair_clock as clock,
    pair_cross as pc,
    pair_panel as pp,
    pair_stress as stress,
    public_state as public,
    signal_history as sh,
    utility,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = pp.DIR / "thresholds"
GATES = tuple(range(30, 81))
RATIOS = (
    0.5,
    0.75,
    1.0,
    1.25,
    1.5,
    1.6,
    1.7,
    1.8,
    1.9,
    1.95,
    2.0,
    2.05,
    2.1,
    2.2,
    2.3,
    2.4,
    2.5,
    2.75,
    3.0,
    3.5,
    4.0,
    5.0,
    6.0,
    8.0,
)


def switch(on, off, days=1):
    require(days >= 1 and len(on) == len(off) and not (on & off).any(), "状态切换冲突")
    flags = np.zeros(len(on), bool)
    state = False
    up = down = 0
    for i in range(len(flags)):
        up = up + 1 if on[i] else 0
        down = down + 1 if off[i] else 0
        if up >= days:
            state = True
        if down >= days:
            state = False
        flags[i] = state
    return flags


def market(x, y):
    frames = []
    for z, stage in ((x, "past"), (y, "recent")):
        with np.load(nested.read(lv.DIR / "events" / stage, "execution.npz")) as f:
            require(np.array_equal(f["days"], z.days), "市场与合约时点不同")
        frame = pd.read_csv(
            nested.read(lv.DIR / "events" / stage, "market.csv"), dtype={"day": str}
        )
        frames.append(frame)
    m = pd.concat(frames, ignore_index=True)
    # 原市场表只有 5、20、60 日均线。2017 年前十日仅作预热，第一笔最早在 2018 年。
    index = (1.0 + m.m1 / 100.0).cumprod()
    m["m_ma10"] = 100.0 * (index / index.shift(1).rolling(10).mean() - 1.0)
    require(m.m_ma10.iloc[10:].notna().all(), "指数日收益缺失")
    a = pd.read_csv(
        nested.read(public.DIR / "population", "market.csv"), dtype={"day": str}
    )
    require(
        np.array_equal(m.day, a.day) and np.array_equal(m.day, np.r_[x.days, y.days]),
        "市场观察日期不同",
    )
    names = tuple(x.view[1])
    v = np.vstack([x.view[2], y.view[2]])
    require(
        names == tuple(y.view[1])
        and np.array_equal(a.advance >= 0.50, v[:, 2])
        and np.array_equal(m.advance >= 0.50, v[:, 2])
        and np.array_equal(m.up_stop >= 2 * m.down_stop, v[:, 9]),
        "市场开关基准不符",
    )
    return m, a, names, v


def options(m, a, names, v):
    for k, name in enumerate(names):
        yield "original", k, 0, 0, 0, v[:, k]
    for source, advance in (("advance", m.advance), ("reference", a.advance)):
        for h in GATES:
            yield source, h, 0, 1, 0, (advance >= h / 100).to_numpy()
    for ratio in RATIOS:
        up = m.up_stop.to_numpy()
        down = m.down_stop.to_numpy()
        yield "limit", ratio, 0, 1, 0, up * 100 >= int(round(ratio * 100)) * down
    for h, b, n in product(range(40, 61, 2), (0, 1, 2, 3, 5, 10), (1, 2, 3)):
        if b == 0 and n == 1:
            continue
        signal = switch(
            (m.advance >= (h + b) / 100).to_numpy(),
            (m.advance < (h - b) / 100).to_numpy(),
            n,
        )
        yield "band", h, b, n, 0, signal
    for k in (1, 2, 3, 5, 8, 10, 15, 20, 40, 60):
        for name, values, sizes in (
            ("breadth", m.advance, range(36, 65, 2)),
            ("abrupt", a.large_spread, (-5, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5)),
            (
                "spread",
                a.limit_spread,
                (-1.5, -1, -0.75, -0.5, -0.25, 0, 0.25, 0.5, 0.75, 1, 1.5),
            ),
            (
                "risk",
                a.volatility,
                (1.0, 1.25, 1.50, 1.75, 2.0, 2.25, 2.5, 2.75, 3.0, 3.5),
            ),
            ("trend", a["mean"], (-1.0, -0.75, -0.5, -0.25, 0, 0.25, 0.5, 0.75, 1)),
        ):
            level = values.rolling(k).mean()
            for h in sizes:
                yield name, h, 0, k, 0, (level >= h / 100).to_numpy()
    for w in (5, 10, 20, 60):
        for h in (-3, -2, -1, -0.5, 0, 0.5, 1, 2, 3):
            yield "index", h, 0, w, 0, (m["m_ma" + str(w)] > h).to_numpy()
    for score, limit in product(range(30, 71, 5), range(40, 111, 5)):
        yield (
            "hot",
            score,
            limit,
            0,
            0,
            ((m.score >= score) & (m["count"] >= limit)).to_numpy(),
        )
    for k, days in product(range(len(names)), (1, 2, 3, 5)):
        yield "lag", k, 0, 0, days, np.r_[np.zeros(days, bool), v[:-days, k]]
    for h, previous in product(range(30, 71, 5), repeat=2):
        yield (
            "yesterday",
            h,
            previous,
            0,
            0,
            ((m.advance >= h / 100) & (m.advance_prev < previous / 100)).to_numpy(),
        )
    for density, h in product(range(30, 71, 5), repeat=2):
        yield (
            "oversold",
            density,
            h,
            0,
            0,
            ((m.above20 < density / 100) & (m.advance >= h / 100)).to_numpy(),
        )


def paths(labels):
    distinct = {}
    registry = []
    masks = []
    for name, a, b, c, d, mask in labels:
        key = np.packbits(mask).tobytes()
        if key not in distinct:
            distinct[key] = len(masks)
            masks.append(mask)
        registry.append((name, a, b, c, d, distinct[key]))
    return pd.DataFrame(
        registry, columns=["family", "level", "other", "period", "delay", "path"]
    ), np.stack(masks)


def simulate(z, pairs, conditions, early):
    starts, stop = clock.aligned(z, "past" if early else "recent")
    output = np.empty((len(conditions), len(pairs), 3, len(starts), 4), np.float64)
    a = pairs.yes.to_numpy(np.int32)[None, :, None]
    b = pairs.no.to_numpy(np.int32)[None, :, None]
    tic = perf_counter()
    for i in range(0, len(conditions), 8):
        used = conditions[i : i + 8]
        raw = np.where(used[:, None, :], a, b)
        raw[raw == pc.N - 1] = -1
        plan = raw.reshape(-1, len(z.days))
        for j in range(3):
            price = pc.one_leg(z, j + 1)
            data = stress.runs(plan, starts, *price, *price[:2])
            output[i : i + len(used), :, j] = data[:, :, :4].reshape(
                len(used), len(pairs), len(starts), 4
            )
            if i == 0 or i % 400 == 0:
                for k, start in enumerate(starts):
                    probes = plan[::59]
                    reference = pc.tr.simulate(
                        probes, np.ones_like(probes, bool), *price, start, stop
                    )
                    require(
                        np.allclose(
                            data[::59, k, :4],
                            bank.observe(*reference, 0, stop - start),
                            atol=1e-10,
                            rtol=1e-10,
                        ),
                        "切换阈值复算失败",
                    )
        if i % 160 == 0 or i + len(used) == len(conditions):
            print(
                early,
                i + len(used),
                len(conditions),
                len(pairs),
                round(perf_counter() - tic, 1),
                flush=True,
            )
    return output


def main():
    init()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    x, y = sh.original(True), sh.original(False)
    m, a, names, v = market(x, y)
    q, h = paths(options(m, a, names, v))
    sample = np.arange(len(m))
    for day in (243, 1120, 1240, 1700, 2255):
        old = list(options(m.iloc[:day], a.iloc[:day], names, v[:day]))
        require(
            all(
                np.array_equal(row[-1], h[int(q.path.iat[t]), :day])
                for t, row in enumerate(old)
            )
            and len(old) == len(q),
            "截断后出现未来状态变化",
        )
    require(np.array_equal(sample, np.arange(v.shape[0])), "状态轴有误")
    ids = pd.read_csv(nested.read(pp.DIR, "ids.csv"))
    pairs = (
        ids[["yes", "no"]]
        .drop_duplicates()
        .reset_index(drop=True)
        .rename_axis("pair")
        .reset_index()
    )
    profiles = ids.merge(pairs, on=["yes", "no"], validate="many_to_one")
    require(
        len(profiles) == len(ids) and np.array_equal(profiles.id, ids.id),
        "策略顺序改变",
    )
    if args.limit:
        h = h[: max(len(names), args.limit)]
        q = q[q.path < len(h)]
    folder = DIR / ("pilot" if args.limit else "all")
    table(folder / "methods.csv", q)
    table(folder / "pairs.csv", pairs)
    table(folder / "profiles.csv", profiles)
    np.savez_compressed(folder / "masks.npz", mask=h, days=m.day.to_numpy(str))
    left = simulate(x, pairs, h[:, : len(x.days)], True)
    right = simulate(y, pairs, h[:, len(x.days) :], False)
    full = np.concatenate([left, right], axis=3)
    require(
        np.isfinite(full).all()
        and (full[..., 3] >= 0).all()
        and (full[..., 3] <= 1).all(),
        "净值统计异常",
    )
    control = full[profiles.state.to_numpy(), profiles.pair.to_numpy()]
    metrics = pd.read_parquet(nested.read(pp.DIR, "metrics.parquet"))
    ref = metrics[metrics.delay == 0].sort_values(["id", "risk", "begin"])
    require(
        np.allclose(ref[bank.DAILY], control.reshape(-1, 4), rtol=1e-10, atol=1e-10),
        "基本切换复算不同",
    )
    np.savez_compressed(folder / "performance.npz", data=full)
    focus = []
    for i in [2, 5, 6, 7, 8, 26, 27, 28, 39]:
        rows = (
            pd.DataFrame(full[:, profiles.pair.iat[i], 1, 4, :], columns=bank.DAILY)
            .rename_axis("path")
            .reset_index()
        )
        rows["win"] = rows.w / rows.n.replace(0, np.nan)
        focus.append(utility.annotate(rows).assign(id=i))
    table(folder / "featured.csv", pd.concat(focus, ignore_index=True))
    dump(
        folder / "audit.json",
        dict(
            source=digest(__file__),
            dates=len(m),
            states=len(h),
            presets=len(q),
            pairs=len(pairs),
            tests=len(q) * len(pairs) * 27,
            checks=len(ref),
            files={
                p.name: digest(p)
                for p in folder.iterdir()
                if p.suffix in (".csv", ".npz")
            },
        ),
    )


if __name__ == "__main__":
    main()
