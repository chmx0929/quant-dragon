"""历史阶段选择收盘参照价与窗口。先写入准入和排名表，再接入之后的账户表现。"""

import argparse
import numpy as np
import pandas as pd
from . import nested, witness_anchors as wa, decision_cross as dc
from .common import init, table, digest, dump
from ..settings import require

DIR = wa.DIR / "training"
SPANS = {"past": (2018, 2019, 2020, 2021), "formation": (2022, 2023, 2024)}
CRITERIA = ("median", "neighbor", "mix")


def read(case, tag):
    source = wa.DIR / case / ("past" if tag == "past" else "recent")
    # 只使用相应的历史窗。入场的股票在样本结束仍持有时，以当日市值计价。
    settings = pd.read_parquet(nested.read(source, "parameters.parquet"))
    x = pd.read_parquet(
        nested.read(source, "metrics.parquet"), filters=[("period", "==", tag)]
    )
    return settings, x


def neighbors(meta):
    lookup = {
        (int(r.low), int(r.high), r.method, r.depth): r.variant
        for r in meta.itertuples()
    }
    steps = {v: i for i, v in enumerate(wa.DEPTH)}
    table = np.full((len(meta), 27), len(meta), np.int32)
    for row in meta.itertuples():
        i = steps[row.depth]
        breaks = wa.DEPTH[max(0, i - 1) : i + 2]
        join = [
            lookup[(a, b, row.method, d)]
            for a in range(max(5, row.low - 1), min(20, row.low + 1) + 1)
            for b in range(max(a, row.high - 1), min(20, row.high + 1) + 1)
            for d in breaks
        ]
        table[row.variant, : len(join)] = join
    return table


def train(meta, x, tag, adj):
    require(
        x.period.eq(tag).all() and sorted(x.begin.unique()) == list(SPANS[tag]),
        "未正确隔离训练日期",
    )
    n = x.pivot(index="variant", columns="begin", values="n").reindex(meta.variant)
    s = x.pivot(index="variant", columns="begin", values="combined").reindex(
        meta.variant
    )
    require(n.notna().all().all() and s.notna().all().all(), "历史账户缺失")
    score = np.median(s.to_numpy(), axis=1)
    allowed = (n.min(axis=1).to_numpy() >= 3) & (n.iloc[:, 0].to_numpy() >= 15)
    values = np.r_[score, np.nan][adj]
    low = np.nanquantile(values, 0.25, axis=1)
    table = meta.assign(
        available=allowed, median=score, neighbor=low, mix=0.5 * (score + low)
    )
    table["trades"] = n.iloc[:, 0].to_numpy()
    table["worst"] = s.min(axis=1).to_numpy()
    table["width"] = table.high - table.low + 1
    return table


def freeze(case):
    dest = DIR / case
    choices = []
    adjacent = None
    for tag in SPANS:
        meta, x = read(case, tag)
        if adjacent is None:
            reference = meta.copy()
            adjacent = neighbors(meta)
        require(meta.equals(reference), "训练菜单不同")
        scored = train(meta, x, tag, adjacent)
        table(dest / (tag + ".parquet"), scored)
        for method in ("all", *wa.NAMES):
            frames = scored[
                scored.available & ((scored.method == method) | (method == "all"))
            ]
            require(len(frames) > 0, "没有合格的训练方案")
            for key in CRITERIA:
                # 同分时按较宽、较早的区间和固定清单顺序处理。
                first = frames.sort_values(
                    [key, "width", "variant"],
                    ascending=[False, False, True],
                    kind="stable",
                ).iloc[0]
                choices.append(
                    dict(tag=tag, category=method, rule=key, **first.to_dict())
                )
    picked = pd.DataFrame(choices)
    table(dest / "ranking.csv", picked)
    dump(
        dest / "audit.json",
        dict(
            case=case,
            source=digest(__file__),
            trials=len(picked),
            files={
                name: digest(dest / name)
                for name in ["ranking.csv", "past.parquet", "formation.parquet"]
            },
        ),
    )
    print(case, len(picked), picked.variant.nunique(), flush=True)


def review(case):
    dest = DIR / case
    rank = pd.read_csv(nested.read(dest, "ranking.csv"))
    meta, x = read(case, "recent")
    require(
        rank[["variant", "low", "high", "depth", "method"]].merge(meta).shape[0]
        == len(rank),
        "参数定义变更",
    )
    linked = rank.merge(x, on="variant", validate="many_to_many")
    actual = linked[(linked.tag == "past") | (linked.begin >= 2025)]
    require(len(actual) == len(CRITERIA) * (len(wa.NAMES) + 1) * 7, "迁移年度不完整")
    table(dest / "transfer.csv", actual)
    dump(
        dest / "after.json",
        dict(base=digest(dest / "audit.json"), out=digest(dest / "transfer.csv")),
    )
    print(case, len(actual), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case", choices=dc.PRIMARY)
    cli.add_argument("phase", choices=["train", "review"])
    args = cli.parse_args()
    init()
    (freeze if args.phase == "train" else review)(args.case)


if __name__ == "__main__":
    main()
