"""开发和筛选，始终拒绝 2026 行情。先粗筛结构，再完整交叉交易维度。"""

from __future__ import annotations

import argparse
from dataclasses import asdict
import itertools
from time import perf_counter

import numpy as np
import pandas as pd
from numba import set_num_threads

from . import account, candidates, features, pools, rules
from .common import (
    COST,
    HERE,
    OUT,
    POOLS,
    PRICE_HASH,
    SCREEN,
    SIDE,
    START,
    TRAIN,
    digest,
    panel,
    read,
    save,
    window,
)

# 阶段 A 不按交易结果挑选单个星期。阶段 B 只扩展 96 个结构。
STRUCTURE = tuple(tuple(range(n)) for n in (4, 7, 5, 14, 7))
COARSE = (tuple(range(5)), (0,), (0, 2, 3), (0,), (3, 10), (0, 1, 3, 4, 11))
DETAIL = (
    tuple(range(5)),
    (0,),
    tuple(range(5)),
    (0, 5, 20),
    (1, 3, 5, 10),
    (0, 1, 2, 3, 4, 5, 8, 10, 11, 13, 14, 15, 16, 18),
)
N_KEEP = 96
NAMES = ("train", "screen")
SOURCE = (
    "account.py",
    "features.py",
    "rules.py",
    "pools.py",
    "candidates.py",
    "grid.py",
    "common.py",
    "PROTOCOL.md",
)


def table(x):
    return np.array(list(itertools.product(*x)), dtype=np.int32)


def specifications():
    return dict(
        prices=PRICE_HASH,
        through=SCREEN,
        coarse=COARSE,
        detail=DETAIL,
        structure=STRUCTURE,
        slots=N_KEEP,
        cost=COST,
        signal_size=rules.MAX_PICK,
        code={f: digest(HERE / f) for f in SOURCE},
        library=pools.source_hashes(),
        catalog=rules.LABEL,
        pool_inputs={
            f"{kind}_{d}": digest(OUT / f"pool_{kind}_{d}.json")
            for kind in POOLS
            for d in (TRAIN, SCREEN)
        },
    )


def register():
    """研究版本锁在看到任何搜索收益以前。有变化须创建独立版本，拒绝覆盖原锁。"""
    import json

    path = OUT / "design.json"
    proposal = specifications()
    if not path.exists():
        save(path, proposal)
    if read(path) != json.loads(json.dumps(proposal)):
        raise ValueError("与事前锁定的逻辑或输入不同")
    print(
        "design",
        digest(path),
        len(table(STRUCTURE)) * len(table(COARSE)),
        N_KEEP * len(table(DETAIL)),
        flush=True,
    )


def blocks(z, info, structures):
    cached = None
    last = None
    for head, entries in itertools.groupby(structures, key=lambda r: tuple(r[:3])):
        wave, role, age = head
        if cached != (wave, role):
            last = candidates.latest(info.ri, *z.eligible.shape, wave, role)
            cached = (wave, role)
        rows = np.asarray(list(entries), np.int32)
        pack = candidates.sparse(z, info, *head, last=last)
        daily = candidates.shortlist(
            rows[:, 3:].copy(), z.rank, info.gain, *pack, rules.MAX_PICK
        )
        yield rows, daily


def run(z, info, structures, params, periods):
    if z.p.days[-1] > SCREEN:
        raise ValueError("不能在选参中加载复核数据")
    start = perf_counter()
    renew = np.empty((0, 0), bool)
    size = len(structures) * len(params)
    stats = np.empty((len(periods), size, len(account.FIELDS)), np.float32)
    pos = 0
    for seq, (rows, books) in enumerate(blocks(z, info, structures)):
        stop = pos + len(rows) * len(params)
        for idx, (left, right) in enumerate(periods):
            stats[idx, pos:stop] = account.batches(
                books, params, z.daily, info.ri, info.paths, renew, left, right, SIDE
            )
        pos = stop
        if seq % 10 == 0:
            print(
                info.source,
                pos,
                "/",
                size,
                "elapsed",
                round(perf_counter() - start, 1),
                flush=True,
            )
    if pos != size or not np.all(np.isfinite(stats)):
        raise ValueError("扫描结果不完整")
    return stats


def score(frame, period):
    """两套库混合评分前，分别按收益、胜率、日回撤及最差年计分。比例用小数。"""
    train = period == "train"
    n, days, dd, years = (60, 30, 0.30, 3) if train else (15, 8, 0.25, 1)
    win = frame.wins / frame.closed.clip(lower=1)
    success = (
        (frame.closed >= n)
        & (frame.entry_days >= days)
        & (win >= 0.50)
        & (frame.total > 0)
        & (frame.dd <= dd)
        & (frame.positive_years >= (2 if train else 1))
    )
    performance = (
        100 * np.log1p(frame.total.clip(lower=-0.99)) / years
        + 80 * (win - 0.50)
        - 75 * frame.dd
        + 15 * frame.worst_year.clip(-0.5, 0.5)
    )
    # 防止只有几笔的极端收益进入结构筛选。最后的资格检查仍必须同时通过。
    scale = np.minimum(frame.closed / n, frame.entry_days / days).clip(0.0, 1.0)
    return (scale * performance - 40 * (1 - scale)).to_numpy(), success.to_numpy()


def combined(frame, period):
    a, b = [], []
    for kind in POOLS:
        metrics = frame[[f"{kind}_{k}" for k in account.FIELDS]]
        metrics = metrics.set_axis(account.FIELDS, axis=1)
        sc, passed = score(metrics, period)
        a.append(sc)
        b.append(passed)
    weaker = np.minimum(*a)
    return 0.70 * weaker + 0.30 * np.mean(a, axis=0), np.logical_and(*b)


def index_grid(structures, params):
    return pd.DataFrame(
        np.column_stack(
            (
                np.repeat(structures, len(params), axis=0),
                np.tile(params, (len(structures), 1)),
            )
        ).astype(np.int16),
        columns=rules.AXES,
    )


def collect(phase, structures, params):
    until = TRAIN if phase == "coarse" else SCREEN
    p = panel(until)
    periods = [window(p, START, TRAIN)]
    if phase != "coarse":
        periods.append(window(p, "20250101", SCREEN))
    z = features.prepare(p)
    result = [index_grid(structures, params) for _ in periods]
    for source in POOLS:
        info = candidates.library(p, source)
        stats = run(z, info, structures, params, periods)
        for i, values in enumerate(stats):
            for j, k in enumerate(account.FIELDS):
                result[i][f"{source}_{k}"] = values[:, j]
        del stats, info
    for df, key in zip(result, NAMES):
        df["score"], df["pass"] = combined(df, key)
        df.to_parquet(OUT / f"{phase}_{key}.parquet", index=False)
        print(phase, key, "passing", int(df["pass"].sum()), flush=True)
    return result


def shortlist(train):
    raw = train["score"].to_numpy().reshape(-1, len(table(COARSE)))
    ok = train["pass"].to_numpy().reshape(raw.shape)
    # 按交易邻域表现选结构，不用单行极值。每一结构包含 150 个相同权重的配置。
    struct = pd.DataFrame(table(STRUCTURE), columns=rules.BOOK)
    struct["qualified"] = ok.sum(axis=1)
    struct["top10"] = np.sort(raw, axis=1)[:, -10:].mean(axis=1)
    struct["median"] = np.median(raw, axis=1)
    struct["score"] = (
        0.65 * struct.top10 + 0.35 * struct["median"] + 5 * ok.mean(axis=1)
    )
    struct["any"] = struct.qualified > 0
    # 先选结构中至少有一行通过者，缺额仅供探索。不同排序的同类方向最多保留两行。
    ordered = struct.sort_values(["any", "score"], ascending=False, kind="stable")
    heads = list(rules.BOOK[:-1])
    chosen = ordered[ordered.groupby(heads, sort=False).cumcount() < 2].head(N_KEEP)
    struct["selected"] = struct.index.isin(chosen.index)
    struct.to_csv(OUT / "structure_scores.csv", index=False)
    return struct.loc[struct.selected, list(rules.BOOK)].to_numpy(np.int32)


def robust(values):
    """给中心 60% 权重，另 40% 是一次只更改一个执行维度后的均值（含中心）。"""
    y = values.reshape(-1, *(len(x) for x in DETAIL))
    alt = np.zeros_like(y)
    for axis in (1, 3, 4, 5, 6):
        alt += y.mean(axis=axis, keepdims=True) * 0.2
    return (0.60 * y + 0.40 * alt).ravel()


def freeze(train, screen):
    scores = train[list(rules.AXES)].copy()
    if not scores.equals(screen[list(rules.AXES)]):
        raise ValueError("筛选期参数错位")
    for stage, frame in zip(NAMES, (train, screen), strict=True):
        scores[stage] = robust(frame["score"].to_numpy())
        scores[f"{stage}_pass"] = frame["pass"]
    scores["qualified"] = scores.train_pass & scores.screen_pass
    scores["score"] = 0.60 * scores.train + 0.40 * scores.screen
    scores["count"] = scores.train_pass.astype(int) * 2 + scores.screen_pass.astype(int)
    # 排序平手时按固定网格序号。若没有合格解，保留分阶段最近示例并标为否决。
    order = scores.sort_values(["count", "score"], ascending=False, kind="stable")
    scores["place"] = 0
    scores.loc[order.index, "place"] = np.arange(len(scores)) + 1
    scores.to_parquet(OUT / "selection.parquet", index=False)
    row = order.iloc[0]
    rule = rules.Rule(*(int(row[k]) for k in rules.AXES))
    f = dict(
        rule=asdict(rule),
        terms=rule.terms(),
        row=int(row.name),
        through=SCREEN,
        qualified=bool(row.qualified),
        pass_count=int(scores.qualified.sum()),
        score=float(row.score),
        design=digest(OUT / "design.json"),
        files={},
    )
    for name in (
        "coarse_train.parquet",
        "detail_train.parquet",
        "detail_screen.parquet",
        "structure_scores.csv",
        "selection.parquet",
    ):
        f["files"][name] = digest(OUT / name)
    path = OUT / "frozen.json"
    if path.exists() and read(path) != f:
        raise ValueError("新结果与已冻结版本不一致，拒绝覆盖")
    save(path, f)
    print("freeze", f, flush=True)


def locked(check=True):
    f = read(OUT / "frozen.json")
    if f["through"] != SCREEN or f["design"] != digest(OUT / "design.json"):
        raise ValueError("缺少事前记录")
    if check:
        register()
        for name, value in f["files"].items():
            if digest(OUT / name) != value:
                raise ValueError(f"筛选证据变化 {name}")
    return rules.Rule(**f["rule"])


def search(stage):
    register()
    if (OUT / "frozen.json").exists():
        print("已冻结。复核期不换参。", locked().terms())
        return
    if stage in ("coarse", "all"):
        (train,) = collect("coarse", table(STRUCTURE), table(COARSE))
        shortlist(train)
        del train
    if stage in ("detail", "all"):
        heads = shortlist(pd.read_parquet(OUT / "coarse_train.parquet"))
        freeze(*collect("detail", heads, table(DETAIL)))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("register", "coarse", "detail", "all", "check"))
    cli.add_argument("--threads", type=int, default=8)
    args = cli.parse_args()
    set_num_threads(args.threads)
    if args.stage == "check":
        print(locked().terms())
    else:
        search(args.stage)
