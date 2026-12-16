"""将价格库和角色判定逐轴叉乘。买卖使用 4 号避弱与 19 号退出。"""

from itertools import product
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from . import (
    audit,
    design,
    events,
    fin_universe,
    kernel,
    peers,
    relevance,
    role_axes as axes,
)
from .settings import OUT, SIDE, check, csv, require

BUYS = np.asarray(
    [(p, 4, r, low, h, g, 0, *design.STOCK0) for p, r, low, h, g in axes.BUY]
)
SELLS = np.asarray([(19, tr, h, 1, 0, 0) for tr, h in axes.SELL], np.int32)
MODES = ("joint_fin", "joint", "online")


def tape(a, signals, pairs, members, reg, age, mode):
    rel = peers.group.relations(
        reg.cols, reg.mask, reg.times, reg.invalid, signals, 1, age
    )
    n = len(rel)
    # 本表不使用延迟、其他角色或流量条件。4 和 19 只读取弱群，12 仅用强群。
    a.obs = SimpleNamespace(
        rel=rel,
        flags=np.zeros((n, events.LENGTH + 3), np.int64),
        flow=np.broadcast_to(0.0, (n, events.LENGTH + 3, 14)),
    )
    if mode != "online":
        links = relevance.attach(pairs[mode], a.p, members, reg, signals, rel)
        if mode == "joint_fin":
            q = fin_universe.choose(links, mode)
        else:
            q = relevance.choose(links, mode)
    else:
        q = events.universe(a, mode)
        q = q.loc[q.index.intersection(a.df.index[a.df.pct > 4.5])]
    with patch.object(events, "universe", return_value=q):
        return events.tape(a, mode)


def update(x, reg, state, threshold):
    peers.tune_flags(
        x.signals,
        x.rel,
        x.flags,
        reg.cols,
        reg.mask,
        reg.times,
        reg.invalid,
        state,
        x.a.p.ret,
        *threshold,
    )
    x.buy_args[3][12, :] = (x.flags[:, 0] & 16384) > 0
    x.buy_args[4][0, 4, :] = (x.flags[:, 0] & 512) == 0


def evaluate(x, exits):
    a = x.a
    raw = events.paths(BUYS, x.buy_args, a.begin)
    ids = np.unique(raw)
    require(ids[0] == -1 and len(ids) > 1, "缺少成交")
    ids = ids[1:]
    remap = np.full(len(x.signals) * 3 + 1, -1, np.int32)
    remap[ids] = np.arange(len(ids))
    dates = np.ascontiguousarray(kernel.end_dates(SELLS, ids, exits).T)
    require(dates.min() >= 0, "截断的持仓")
    idx, curves = kernel.table(
        dates, ids, x.signals, a.p.mark, a.p.aopen, SIDE, a.stop, a.cuts, a.begin
    )
    return kernel.batch(remap[raw], dates, idx, curves, a.begin, a.stop, a.cuts)


def batch(x, reg, state, spec, age):
    exits = events.exit_args(x)
    out = []
    for k, threshold in enumerate(axes.TRIGGERS):
        update(x, reg, state, threshold)
        rows = evaluate(x, exits)
        if k == 0 or k == len(axes.TRIGGERS) - 1:
            i, j = np.unravel_index(int(rows[:, :, 0].argmax()), rows.shape[:2])
            audit.verify_summary(rows[i, j], *audit.trace(x, BUYS[i], SELLS[j]))
            if k == 0 and age == 120 and spec == axes.BOOK_GRID[0]:
                frame = pd.read_csv(OUT / (x.mode + "_periods.csv")).set_index("period")
                actual = frame.loc["full", ["equity", "dd", "n", "w"]].to_numpy(float)
                require(
                    np.allclose(rows[0, 0, [0, 1, 4, 5]], actual, rtol=0, atol=1e-9),
                    "默认角色回放偏离",
                )
        out.append(rows)
    return np.stack(out)


def inputs(a):
    members = np.load(OUT / "members.npy")
    signals = a.df[["t", "j"]].to_numpy(np.int32)
    proof = pd.read_parquet(OUT / "proof.parquet")
    valid = events.stock0(a.df) & (a.df["tail"] <= 0.75) & (a.df.pct > 4.5)
    probe = proof[proof.rid.isin(a.df.index[valid])]
    ratio = pd.read_parquet(OUT / "financial_ranks.parquet").drop(columns="concept")
    modern = probe.merge(
        ratio[ratio.is_main | ratio.is_front],
        on=["rid", "k", "code"],
        validate="one_to_one",
    )
    modern = modern.assign(
        confirmed_peer_count=np.nan, confirmed_peer="", also_profile=modern.qualified
    )
    pairs = {"joint": probe[probe.qualified].copy(), "joint_fin": modern}
    state = peers.group.prices(a.p)
    return signals, pairs, members, state


def collect():
    top = []
    summary = []
    margin = []
    for mode in MODES:
        default = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"]
        values = np.asarray(
            [
                np.load(axes.DEST / f"{mode}_{i}.npy", mmap_mode="r")
                for i in range(len(axes.BOOK_GRID))
            ]
        )
        z = values.reshape(-1, len(kernel.FIELDS))
        eq, dd, tr, screen, n, w, early, _, m25, _ = z.T
        from .search import scores, NAMES

        for label, score in zip(NAMES, scores(z, default), strict=True):
            if not np.isfinite(score).any():
                continue
            pick = score.argmax()
            i, j, k, b, s = np.unravel_index(pick, values.shape[:-1])
            coord = (
                *axes.BOOK_GRID[i],
                axes.AGES[j],
                *axes.TRIGGERS[k],
                *axes.BUY[b],
                *axes.SELL[s],
            )
            top.append(
                dict(
                    mode=mode,
                    choice=label,
                    score=score[pick],
                    **dict(zip(axes.COLS, coord, strict=True)),
                    **dict(zip(kernel.FIELDS, z[pick], strict=True)),
                )
            )
        match = (
            (eq > default.equity + 1e-10)
            & (dd <= default.dd + 1e-12)
            & (n >= 80)
            & (w >= default.win * n - 1e-9)
        )
        summary.append(
            dict(
                mode=mode,
                n=len(eq),
                positive=(eq > 1 + 1e-12).sum(),
                better=(eq > default.equity + 1e-10).sum(),
                dominant=match.sum(),
                n_roles=values.shape[0] * values.shape[1] * values.shape[2],
                median=np.median(eq),
                max=eq.max(),
                fixed_max=values[:, :, :, 0, 0, 0].max(),
            )
        )
        main = values[:, :, :, 0, 0, :].reshape(-1, len(kernel.FIELDS))
        for (c, age, t), r in zip(
            product(axes.BOOK_GRID, axes.AGES, axes.TRIGGERS), main, strict=True
        ):
            margin.append(
                dict(
                    mode=mode,
                    **dict(zip(axes.COLS[:8], (*c, age, *t), strict=True)),
                    **dict(zip(kernel.FIELDS, r, strict=True)),
                )
            )
    csv("role_totals.csv", pd.DataFrame(summary))
    csv("role_best.csv", pd.DataFrame(top))
    csv("role_fixed.csv", pd.DataFrame(margin))
    print(pd.DataFrame(summary).to_string(index=False), flush=True)


def main():
    check()
    a = events.assets()
    signals, pairs, members, state = inputs(a)
    axes.DEST.mkdir(parents=True, exist_ok=True)
    for i, spec in enumerate(axes.BOOK_GRID):
        clock = perf_counter()
        waves = axes.get_book(a.p, a.base, spec)
        reg = peers.registry(a.p, waves)
        a.book = f"axis_{i}"
        for mode in MODES:
            file = axes.DEST / f"{mode}_{i}.npy"
            if file.exists():
                continue
            chunks = []
            for age in axes.AGES:
                x = tape(a, signals, pairs, members, reg, age, mode)
                chunks.append(batch(x, reg, state, spec, age))
            output = np.stack(chunks)
            require(
                np.isfinite(output).all()
                and output.shape
                == (len(axes.AGES), len(axes.TRIGGERS), len(BUYS), len(SELLS), 10),
                "网格结果无效",
            )
            tmp = file.with_suffix(".temp.npy")
            np.save(tmp, output)
            tmp.replace(file)
            print(i, spec, mode, round(perf_counter() - clock, 2), flush=True)
    collect()


if __name__ == "__main__":
    main()
