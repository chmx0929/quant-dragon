"""先按可观察状态切分，再为每个状态独立穷举全部有群形态。结果按单仓重新组合。
从 2024 起每年重选。决策日只读上个年末已经可见的收盘和成交。
"""

import json
import time
import numpy as np
import pandas as pd
from numba import set_num_threads, njit, prange

from .account import summaries, sweep
from .common import OUT, load, folder, dump
from .replay import Replay, stats, verify_single, periods
from .rules import EXITS, NRULE, CAPS
from .select import regimes, metric, routing, description
from .switches import combine

KEYS = ("上涨占比≥50%", "站上20日线≥50%", "大盘成交比≥1.1")
# 按选股口诀、同群过滤和市场大类保留分支，参数选择取邻域平滑及原始综合分两项。
CHUNK = 120


@njit(cache=True, parallel=True)
def shortlist(grid, minimum):
    nr, ng, nc, ns, _ = grid.shape
    out = np.full((nr, 2, 2, 4), -1.0e8)
    for r in prange(nr):
        raw = np.empty((nc, ns))
        for g in range(ng):
            typ = int(g >= 16)
            for c in range(nc):
                for s in range(ns):
                    eq, dd, n, w = grid[r, g, c, s]
                    raw[c, s] = (
                        np.log2(max(1.0e-15, eq))
                        + 10 * (w - 0.5 * n) / (n + 20.0)
                        - 10 * dd
                    )
            for c in range(nc):
                for s in range(ns):
                    if grid[r, g, c, s, 2] < minimum or grid[r, g, c, s, 0] <= 0:
                        continue
                    z = raw[c, s]
                    across = 0.0
                    for j in range(nc):
                        across += raw[j, s]
                    mean = z
                    if s > 0:
                        start, step, total = (1, 45, 5) if s < 226 else (226, 6, 3)
                        first = start + (s - start) % step
                        mean = 0.0
                        for h in range(total):
                            mean += raw[c, first + h * step]
                        mean /= total
                    for opt in range(2):
                        v = (
                            z
                            if opt == 0
                            else (0.5 * z + 0.25 * mean + 0.25 * across / nc)
                        )
                        if v > out[r, typ, opt, 0]:
                            out[r, typ, opt, 0] = v
                            out[r, typ, opt, 1] = g
                            out[r, typ, opt, 2] = c
                            out[r, typ, opt, 3] = s
    return out


def fit(endyear):
    start = time.perf_counter()
    tag = "recent"
    sim = Replay(tag)
    market = pd.read_csv(folder(tag) / "market.csv")
    end = int((market.day // 10000 <= endyear).sum())
    state = regimes(market.iloc[:end])
    et, ej, eg = [load(tag, k) for k in ("event_t", "event_j", "entry_gap")]
    book = summaries(et, ej, eg, sim.sold, sim.opening, sim.mark, end)
    # 不打印或缓存截止日之后的指标。三个状态问题分别做两侧独立拟合。
    masks = np.stack([flag for name in KEYS for flag in (state[name], ~state[name])])
    gates = (masks[:, None, :] & sim.gates[None, :, :end]).reshape(-1, end)
    idx = np.flatnonzero(np.arange(NRULE) % 24 >= 4)
    n_gate = len(sim.gates)
    grid = np.empty((CHUNK, len(gates), len(CAPS), len(EXITS), 4), "f4")
    leaders = np.empty((len(idx), len(masks), 2, 2, 4))
    assert len(idx) % CHUNK == 0
    for offset in range(0, len(idx), CHUNK):
        lines = idx[offset : offset + CHUNK]
        sweep(
            sim.events[lines],
            gates,
            np.array(CAPS),
            et,
            eg,
            sim.sold,
            book,
            0,
            end,
            grid,
        )
        leaders[offset : offset + CHUNK] = shortlist(
            grid.reshape(CHUNK * len(masks), n_gate, len(CAPS), len(EXITS), 4),
            3 * (endyear - 2021),
        ).reshape(CHUNK, len(masks), 2, 2, 4)
        if offset % (8 * CHUNK) == 0:
            print(
                "conditional",
                endyear,
                offset,
                "seconds",
                round(time.perf_counter() - start, 1),
                flush=True,
            )
    # 每个分支按 8 种买点 × 5 种群 × 2 个市场类型 × 2 种评价保留代表。
    winner = None
    counts = []
    for k, name in enumerate(KEYS):
        lines = []
        for leg in (0, 1):
            pool = set()
            for style in range(8):
                for group in range(1, 6):
                    valid = np.flatnonzero(
                        (idx // 576 == style) & (idx % 24 // 4 == group)
                    )
                    for segment in range(2):
                        for criterion in range(2):
                            x = leaders[valid, 2 * k + leg, segment, criterion]
                            row = int(np.argmax(x[:, 0]))
                            if x[row, 0] > -1.0e7:
                                pool.add((int(idx[valid[row]]), *map(int, x[row, 1:])))
            lines.append(sorted(pool))
        choices = lines[0] + lines[1]
        entries = []
        for r, m, c, s in choices:
            e = sim.events[r, : end - 1]
            entries.append(
                np.where((e >= 0) & sim.gates[m, : end - 1] & (eg[e] < CAPS[c]), e, -1)
            )
        exits = np.array([q[3] for q in choices])
        nleft = len(lines[0])
        perf = combine(
            state[name][None, :], np.stack(entries), exits, exits, sim.sold, book, end
        )
        perf = perf[0, :nleft, nleft:]
        eq, dd, n, w, left = np.moveaxis(perf, -1, 0)
        u = metric(eq, dd, n, w)
        good = (np.minimum(left, n - left) >= 3 * (endyear - 2021)) & (eq > 0.0)
        i, j = np.unravel_index(np.argmax(np.where(good, u, -np.inf)), u.shape)
        assert good[i, j]
        counts.append(
            dict(
                condition=name,
                total=int(good.size),
                qualified=int(good.sum()),
                score=float(u[i, j]),
            )
        )
        if winner is None or u[i, j] > winner[0]:
            winner = (
                u[i, j],
                dict(switch=name, yes=list(lines[0][i]), no=list(lines[1][j])),
                perf[i, j, :4],
            )
    model = winner[1]
    data = dict(
        cutoff=int(market.day.iloc[end - 1]),
        model=model,
        score=float(winner[0]),
        counts=counts,
        yes=description(model["yes"]),
        no=description(model["no"]),
        evaluations=len(gates) * len(idx) * len(CAPS) * len(EXITS),
    )
    daily, _ = sim.run(model, until=str(data["cutoff"]))
    verify_single(stats(daily), winner[2])
    print(
        endyear,
        "winner",
        model,
        stats(daily),
        round(time.perf_counter() - start, 1),
        flush=True,
    )
    file = OUT / f"conditional_{endyear}.json"
    if file.exists() and json.loads(file.read_text(encoding="utf8")) != data:
        raise RuntimeError("已有不同版本")
    dump(file, data)


def walk_route(prefix="conditional"):
    days = load("recent", "graph_days")
    plan = np.zeros((len(days), 4), dtype=int)
    for y in (2024, 2025, 2026):
        model = json.loads((OUT / f"{prefix}_{y - 1}.json").read_text(encoding="utf8"))[
            "model"
        ]
        mask = np.char.startswith(days, str(y))
        plan[mask] = routing("recent", model)[mask]
    return plan


if __name__ == "__main__":
    set_num_threads(11)
    for y in (2023, 2024, 2025, 2026):
        fit(y)
    d, o = Replay("recent").run(None, start="20240101", route=walk_route())
    d.to_csv(OUT / "walk_daily.csv", index=False)
    o.to_csv(OUT / "walk_orders.csv", index=False, encoding="utf-8-sig")
    print(pd.DataFrame(periods(d)).round(4).to_string(index=False))
