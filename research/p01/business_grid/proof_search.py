"""四个业务判断轴与全部买卖规则交叉。先按完整决策输入复用等价口径，再逐规则验证原始编号。"""

import argparse
from hashlib import sha256
import json
from time import perf_counter
from unittest.mock import patch
import numpy as np
import pandas as pd

from . import (
    audit,
    design,
    events,
    extensions,
    full_cross,
    halt,
    kernel,
    proof_axes as ax,
    replay,
)
from .settings import OUT, check, require

DIR = ax.ROOT / "grids"
KEYS = [*ax.KEYS, "slug"]
MODULE = "joint_fin"


def equal_tapes(x, y):
    fields = ("signals", "ordinary", "flags", "rel")

    def same(a, b):
        return np.array_equal(a, b, equal_nan=True)

    return (
        all(same(getattr(x, z), getattr(y, z)) for z in fields)
        and all(same(i, j) for i, j in zip(x.buy_args, y.buy_args, strict=True))
        and x.df[["k", "other", "wave"]].equals(y.df[["k", "other", "wave"]])
    )


def match(a, b, s):
    rows = []
    known = {}
    for spec in ax.definitions():
        standard = ax.folder(spec)
        q = pd.read_parquet(standard / "chosen.parquet")
        x = ax.tape(a, q)
        h = sha256(full_cross.grid_hash(x, b, s).encode())
        h.update(
            pd.util.hash_pandas_object(x.df[["k", "other", "wave"]])
            .to_numpy()
            .tobytes()
        )
        signature = h.hexdigest()
        if signature in known:
            orig = known[signature]
            parent = ax.ROOT / orig
            src = pd.read_parquet(parent / "chosen.parquet")
            require(equal_tapes(x, ax.tape(a, src)), "等价组内容不一致")
        else:
            orig = known[signature] = standard.name
        rows.append(
            dict(
                **dict(zip(ax.KEYS, spec, strict=True)),
                slug=standard.name,
                parent=orig,
                signature=signature,
            )
        )
    table = pd.DataFrame(rows)
    require(
        len(table) == len(set(ax.definitions())) == table.slug.nunique(),
        "业务规则尚未全部就绪",
    )
    return table


def compare(spec, meta, d):
    if spec not in ax.CHECK:
        return
    mode = ax.CHECK[spec]
    key = "strategy_base_" + mode
    source = "all_grid" if mode in extensions.MAIN else "extension"
    totals = pd.read_csv(OUT / (source + "_totals.csv")).set_index("slug").loc[key]
    for k in (
        "signals",
        "count",
        "b_paths",
        "s_paths",
        "evaluated",
        "dominant",
        "training",
        "better",
    ):
        require(int(totals[k]) == int(meta[k]), "既有网格计数偏离 " + k)
    winners = pd.read_csv(OUT / (source + "_best.csv"))
    q = winners[winners.slug == key].sort_values("choice")
    other = d.sort_values("choice")
    require(
        q.choice.tolist() == other.choice.tolist()
        and np.array_equal(q[["buy_id", "sell_id"]], other[["buy_id", "sell_id"]])
        and np.allclose(
            q[list(kernel.FIELDS)], other[list(kernel.FIELDS)], rtol=0, atol=1.0e-9
        ),
        "重叠策略选择不同 " + str(spec),
    )


def collect(a, b, s, index, complete):
    amounts = []
    maxima = []
    for parent, sub in index.groupby("parent", sort=False):
        src = DIR / ("strategy_base_" + MODULE + "_" + parent)
        meta = json.loads((src / "done.json").read_bytes())
        win = pd.read_csv(src / "winners.csv")
        q = pd.read_parquet(ax.ROOT / parent / "chosen.parquet")
        x = ax.tape(a, q)
        require(
            meta["version"] == full_cross.grid_hash(x, b, s)
            and meta["count"] == len(b) * len(s),
            "业务网格缺坐标",
        )
        out = []
        for row in win.itertuples():
            h, o = audit.trace(x, b[row.buy_id], s[row.sell_id])
            audit.verify_summary([getattr(row, k) for k in kernel.FIELDS], h, o)
            out.append(
                dict(
                    choice=row.choice,
                    buy_id=row.buy_id,
                    sell_id=row.sell_id,
                    score=row.score,
                    **dict(
                        zip(
                            kernel.FIELDS,
                            [getattr(row, k) for k in kernel.FIELDS],
                            strict=True,
                        )
                    ),
                    later=row.equity / row.train - 1,
                    r26=row.equity / row.screen - 1,
                    **halt.stopped(h, o),
                )
            )
        for rec in sub.to_dict("records"):
            spec = tuple(rec[k] for k in ax.KEYS)
            compare(spec, meta, win)
            amounts.append(
                {
                    **rec,
                    **{
                        k: meta[k]
                        for k in (
                            "count",
                            "b_paths",
                            "s_paths",
                            "evaluated",
                            "checked",
                            "training",
                            "dominant",
                            "better",
                        )
                    },
                }
            )
            maxima.extend([{**rec, **j} for j in out])
    d = pd.DataFrame(amounts)
    w = pd.DataFrame(maxima)
    require(
        not w.duplicated(["slug", "choice"]).any() and d.slug.nunique() == len(index),
        "口径重复或漏计",
    )
    expected = len(b) * len(s) * len(index)
    require(d["count"].sum() == expected, "业务轴组合未闭合")
    if complete:
        replay.persist(ax.ROOT, "totals", d)
        replay.persist(ax.ROOT, "winners", w)
        best = w.sort_values(
            ["score", "slug", "buy_id", "sell_id"], ascending=[False, True, True, True]
        ).drop_duplicates("choice")
        replay.persist(ax.ROOT, "best", best)
    print(
        "rules",
        len(d),
        "unique",
        d.parent.nunique(),
        "nominal",
        expected,
        "effective",
        d.drop_duplicates("parent").evaluated.sum(),
        flush=True,
    )
    print(
        w.groupby("choice").equity.agg(["size", "min", "median", "max"]).to_string(),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--limit", type=int, default=0)
    cli.add_argument("--collect", action="store_true")
    opt = cli.parse_args()
    check()
    a = events.assets()
    events.with_book(a, "base")
    b, s = design.grid("strategy")
    baseline = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"]
    plans = match(a, b, s)
    replay.persist(ax.ROOT, "mapping", plans)
    parent = plans.parent.unique()
    start = perf_counter()
    print("definitions", len(plans), "distinct", len(parent), flush=True)
    if opt.limit:
        parent = parent[: opt.limit]
        plans = plans[plans.parent.isin(parent)]
    if not opt.collect:
        for z, key in enumerate(parent):
            q = pd.read_parquet(ax.ROOT / key / "chosen.parquet")
            # 只对研究账户替换信号表。重复使用已核对的全买卖网格生成过程。
            with (
                patch.object(extensions, "ROOT", DIR),
                patch.object(events, "universe", return_value=q),
            ):
                extensions.compact(a, MODULE + "_" + key, b, s, baseline)
            print(
                "proof",
                z + 1,
                len(parent),
                key,
                round(perf_counter() - start, 2),
                flush=True,
            )
    collect(a, b, s, plans, not opt.limit)


if __name__ == "__main__":
    main()
