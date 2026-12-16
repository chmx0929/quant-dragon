"""独立观察的先期择优、跨段重放、局部扰动和全段探索性统计。"""

import argparse
from math import prod
from time import perf_counter
from unittest.mock import patch
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    bank,
    guarded,
    nested,
    relearn as rl,
    signal_history as sh,
    signal_ranks as sr,
    signal_switch as sw,
    utility,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = sw.DIR / "transfer"
PAST = sw.DIR / "all/past"
RECENT = sw.DIR / "all/recent"
EARLY = sw.DIR / "to2024"
DIM = (
    len(sr.WINDOWS),
    len(sr.STYLES),
    len(sr.CHANNELS),
    len(sr.LIMITS),
    len(sr.SHRINK),
    len(sr.UNIVERSE),
    len(sr.CYCLES),
    len(sh.GATES),
    84,
)
N = prod(DIM)
TITLES = ("首个起点", "起点平均", "起点最弱")
TARGETS = ("自身与邻域", "自身", "邻域中位", "邻域下四分位", "自身与下四分位")


def to2024():
    x = sh.original(False)
    z = sw.load("recent", x)
    n = int(x.days.searchsorted("20250101"))
    require(x.days[n - 1] == "20241231", "截止交易日不同")
    p = [(q[:, :n], np.where(s[:, :n] >= n, n, s[:, :n])) for q, s in x.view[3]]
    h = rl.Data(
        (x.days[:n], x.view[1], x.view[2][:n], p, x.prices[2][:n], x.prices[3][:n]),
        x.book,
        x.codes,
    )
    clocks, leaders, support, gates = z[:4]
    # 早期试验只查截至当时的审计底稿，持仓在 2024 年最后一个交易日收盘计价。
    supply = (
        np.ascontiguousarray(clocks[:, :n]),
        leaders,
        support,
        np.ascontiguousarray(gates[:, :, :n]),
        *[np.ascontiguousarray(a) for a in h.prices],
        np.ascontiguousarray(h.view[2]),
    )
    with patch.object(sw, "YEARS", (sw.YEARS[0], (2022, 2023, 2024))):
        sw.evaluate(h, "recent", supply, EARLY)


def axes():
    delta = [[] for _ in DIM]
    for dim, values in [(0, sr.WINDOWS), (4, sr.SHRINK), (6, sr.CYCLES)]:
        on = sorted(k for k in values if dim != 0 or k > 0)
        for k, row in enumerate(values):
            moves = []
            if row in on:
                j = on.index(row)
                for side in (-1, 1):
                    if 0 <= j + side < len(on):
                        moves.append(values.index(on[j + side]) - k)
            delta[dim].append(moves)
    for dim in (2, 3, 7):
        delta[dim] = [
            [i - k for i in range(DIM[dim]) if i != k] for k in range(DIM[dim])
        ]
    table = np.zeros((len(DIM), max(DIM), 10), np.int64)
    for dim, b in enumerate(delta):
        for at, m in enumerate(b):
            table[dim, at, : len(m)] = np.asarray(m, dtype=np.int64) * prod(
                DIM[dim + 1 :]
            )
    return (
        table,
        np.asarray([prod(DIM[i + 1 :]) for i in range(len(DIM))], np.int64),
        np.asarray(DIM, np.int64),
    )


@njit(cache=True, parallel=True)
def sensitivity(scores, moves, stride, dim):
    out = np.empty((len(scores), 3))
    for i in prange(len(scores)):
        local = np.empty(48)
        n = 0
        for k in range(len(dim)):
            here = i // stride[k] % dim[k]
            for ix in range(moves.shape[-1]):
                step = moves[k, here, ix]
                if step == 0:
                    break
                local[n] = scores[i + step]
                n += 1
        # 按线性分位数定义，保留无交易的无效值，不能用剔除坏邻居来美化。
        for j in range(1, n):
            current = local[j]
            a = j
            while a > 0 and current < local[a - 1]:
                local[a] = local[a - 1]
                a -= 1
            local[a] = current
        for b in range(2):
            h = (n - 1) * (0.5 if b == 0 else 0.25)
            k = int(h)
            out[i, b] = local[k] + (h - k) * (local[k + 1] - local[k])
        out[i, 2] = local[0]
    return out


def read(src):
    v = np.load(nested.read(src, "scores.npy"), mmap_mode="r")
    require(v.shape[:3] == (4608, 9, 84) and v.shape[-1] == 4, "独立观察结果不全")
    return v.reshape(N, v.shape[-2], 4)


def score(v):
    x = v[..., 0]
    y = v[..., 1]
    equity = v[..., 2]
    dd = v[..., 3]
    g = np.log2(np.maximum(1e-150, equity)) + 10 * (y - 0.5 * x) / (x + 20) - 10 * dd
    return np.where((x <= 0) | (equity <= 0), sr.INVALID, g)


def coordinates(keys):
    pos = np.asarray(keys, dtype=int)
    g, k = np.divmod(pos, DIM[-1])
    ranking, gate = np.divmod(g, DIM[-2])
    p = pd.read_csv(nested.read(RECENT, "policies.csv"))
    return pd.concat(
        [
            pd.DataFrame(dict(serial=pos)),
            sr.grid().iloc[ranking].reset_index(drop=True),
            sw.methods().iloc[gate].reset_index(drop=True),
            p.iloc[k].reset_index(drop=True),
        ],
        axis=1,
    )


def neighbors(i):
    moves, stride, dim = axes()
    steps = moves[np.arange(len(DIM)), (i // stride) % dim]
    return i + steps[steps != 0]


def ranks(src, until):
    data = read(src)
    u = score(data)
    parts = [u[:, 0], u.mean(axis=1), u.min(axis=1)]
    acceptable = (u > -1e7).all(axis=1)
    reps = []
    for j, g in enumerate(parts):
        usable = (g > -1e7) if j == 0 else acceptable
        g = np.where(usable, g, sr.INVALID)
        side = sensitivity(g, *axes())
        for h, selection in enumerate(
            [(g + side[:, 0]) * 0.5, g, side[:, 0], side[:, 1], (g + side[:, 1]) * 0.5]
        ):
            best = int(np.argmax(np.where(usable, selection, sr.INVALID)))
            near = g[neighbors(best)]
            require(
                np.allclose(side[best], np.quantile(near, [0.5, 0.25, 0])),
                "邻域分位不符",
            )
            reps.append(
                dict(
                    serial=best,
                    until=until,
                    scale=TITLES[j],
                    basis=TARGETS[h],
                    main=(j == 1 and h == 0),
                    value=selection[best],
                    training=g[best],
                    median=side[best, 0],
                    p25=side[best, 1],
                    minimum_score=side[best, 2],
                    total=int(usable.sum()),
                )
            )
    return pd.DataFrame(reps)


def store():
    start = perf_counter()
    choices = []
    for y, src in [(2021, PAST), (2024, EARLY)]:
        q = ranks(src, y)
        choices.append(q)
        print(y, q.serial.tolist(), round(perf_counter() - start, 2), flush=True)
    q = pd.concat(choices, ignore_index=True)
    table(DIR / "locked.csv", q)
    dump(
        DIR / "selection.json",
        dict(
            end=[2021, 2024], source=digest(__file__), hash=digest(DIR / "locked.csv")
        ),
    )


def individual(src, selected, years, tag):
    v = read(src)
    ids = selected.serial.to_numpy()
    output = []
    for j, begin in enumerate(years):
        q = utility.annotate(pd.DataFrame(v[ids, j], columns=bank.DAILY))
        q["win"] = q.w / q.n.replace(0, np.nan)
        output.append(
            pd.concat([q, selected], axis=1).assign(
                period=tag, begin=begin, transfer=selected.until < begin
            )
        )
    return pd.concat(output, ignore_index=True)


def distribution():
    frame = pd.read_csv(DIR / "locked.csv")
    baseline = utility.annotate(
        pd.read_csv(guarded.DIR / "fixed/controls.csv")
    ).set_index("begin")
    data = read(RECENT)
    v = score(data)
    cutoff = baseline.combined.to_numpy()
    advantage = v - cutoff
    previous = read(PAST)
    old = score(previous)
    oldmin = old.min(axis=1)
    early_good = (
        (previous[:, 0, 2] > 1)
        & (previous[:, 0, 3] <= 0.25)
        & (previous[:, 0, 0] >= 20)
    )
    full = data[:, 0, 0] >= 30
    valid = (v > -1e7).all(axis=1)
    measures = [
        ("完整", v[:, 0]),
        ("完整最弱", advantage.min(axis=1)),
        ("各年均值", v.mean(axis=1)),
        ("之前不亏", np.where(early_good, v[:, 0], sr.INVALID)),
        ("之前不亏最弱", np.where(early_good, advantage.min(axis=1), sr.INVALID)),
        ("前后平衡", np.minimum(old[:, 0], v[:, 0])),
        ("两段多期", np.minimum(oldmin, advantage.min(axis=1))),
        ("收益", data[:, 0, 2]),
        ("最近两年", v[:, 3]),
    ]
    stats = []
    joint = (advantage > 0).all(axis=1)
    for name, where in [
        ("全部", np.ones(N, bool)),
        ("早期有盈利", early_good),
        ("早期综合为正", old[:, 0] > 0),
        ("早期全部重启为正", oldmin > 0),
    ]:
        for k, year in enumerate(sw.YEARS[1]):
            z = where & full & valid
            stats.append(
                dict(
                    segment=name,
                    begin=year,
                    cases=int(where.sum()),
                    active=int(z.sum()),
                    ahead=int((z & (advantage[:, k] > 0)).sum()),
                    all_ahead=int((z & joint).sum()),
                    median=float(np.median(v[z, k])) if z.any() else np.nan,
                    highest=float(v[z, k].max()) if z.any() else np.nan,
                )
            )
    table(DIR / "distribution.csv", pd.DataFrame(stats))
    extra = []
    for name, test in measures:
        serial = int(np.argmax(np.where(full & valid, test, sr.INVALID)))
        if test[serial] > -1e7:
            extra.append(dict(serial=serial, until=2026, scale=name, basis="事后最高"))
    for name, z in [("全期", v[:, 0]), ("各期最弱", advantage.min(axis=1))]:
        local = sensitivity(z, *axes())
        for key, g in zip(("中位", "四分位", "最低"), local.T, strict=True):
            for mask, label in [
                (full & valid, "全池"),
                (full & valid & early_good, "早期有盈利"),
            ]:
                point = np.argmax(np.where(mask, g, sr.INVALID))
                extra.append(
                    dict(
                        serial=point, until=2026, scale=name + label, basis="邻域" + key
                    )
                )
    q = pd.concat(
        [
            pd.DataFrame([dict(serial=0, until=0, scale="预设", basis="原始")]),
            frame,
            pd.DataFrame(extra),
        ],
        ignore_index=True,
    )
    coord = coordinates(q.serial)
    selected = pd.concat([q, coord.drop(columns="serial")], axis=1)
    table(DIR / "choices.csv", selected)
    metrics = pd.concat(
        [
            individual(src, selected, years, tag)
            for src, years, tag in [
                (PAST, sw.YEARS[0], "past"),
                (EARLY, sw.YEARS[1][:3], "formation"),
                (RECENT, sw.YEARS[1], "recent"),
            ]
        ],
        ignore_index=True,
    )
    table(DIR / "metrics.csv", metrics)
    cols = ["scale", "basis", "serial", "n", "w", "equity", "dd", "combined"]
    show = metrics[
        (metrics.period == "recent")
        & (metrics.begin == 2022)
        & (metrics["main"].eq(True) | (metrics.until == 0) | (metrics.until == 2026))
    ]
    print(show[cols].round(4).to_string(index=False), flush=True)
    files = [
        "choices.csv",
        "metrics.csv",
        "distribution.csv",
        "selection.json",
        "locked.csv",
    ]
    dump(
        DIR / "audit.json",
        dict(
            rows=N, source=digest(__file__), files={f: digest(DIR / f) for f in files}
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=["to2024", "select", "result", "all"])
    x = cli.parse_args()
    init()
    if x.task in ("to2024", "all"):
        to2024()
    if x.task in ("select", "all"):
        store()
    if x.task in ("result", "all"):
        distribution()


if __name__ == "__main__":
    main()
