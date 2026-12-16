"""以原研究既存的逐笔模拟与时间截断核验全段再训练。"""

from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    bank,
    balance,
    balance_focus as bf,
    nested,
    rank_focus as rf,
    rank_full as fu,
    relearn as rl,
)
from .common import dump, digest, init
from ..settings import require


def compare(data, scores):
    # 2018—2021 无统一的逐日基准，逐个起始日核对累计账户。
    x = pd.read_parquet(nested.read(balance.DIR, "population.parquet"))
    subset = x[
        (x.strong == bf.TARGET) & (x.when == balance.WHEN[0]) & x.weak.isin(bf.LOW)
    ].copy()
    subset["algo"] = "b_" + subset.weak
    y = pd.read_parquet(nested.read(fu.DIR, "population.parquet"))
    item = y[(y.version == 0) & y.plan.isin(rf.WATCH)].rename(columns={"plan": "algo"})
    ref = pd.concat([item, subset], ignore_index=True)
    keys = ["algo", "begin"]
    target = ref.merge(scores, on=keys, validate="one_to_one")
    require(
        len(target) == len(ref) == len(scores) == len(rl.PROFILES) * 9
        and all(
            np.allclose(target[k + "_x"], target[k + "_y"], rtol=1e-10, atol=1e-10)
            for k in bank.DAILY
        ),
        "全时段表现不同",
    )
    prior = pd.concat(
        [pd.read_parquet(nested.read(p, "daily.parquet")) for p in (bf.DIR, rf.DIR)],
        ignore_index=True,
    )
    targets = prior[prior.algo.isin(rl.PROFILES)]
    filtered = data[data.begin >= 2022]
    joined = targets.merge(filtered, on=keys + ["day"], validate="one_to_one")
    require(
        len(joined) == len(filtered) == len(targets)
        and all(np.array_equal(joined[k + "_x"], joined[k + "_y"]) for k in ("n", "w"))
        and np.allclose(joined.nav_x, joined.nav_y, rtol=1e-10, atol=1e-10),
        "主区段逐日净值不符",
    )
    return dict(
        rests=len(ref),
        days=len(joined),
        max_error=float((joined.nav_x - joined.nav_y).abs().max()),
    )


def main():
    init()
    tic = perf_counter()
    root = rl.DIR / "control"
    info = compare(
        pd.read_parquet(nested.read(root, "daily.parquet")),
        pd.read_csv(nested.read(root, "scores.csv")),
    )
    dump(
        rl.DIR / "audit.json",
        dict(
            **info,
            source=digest(root / "audit.json"),
            elapsed=round(perf_counter() - tic, 2),
        ),
    )
    print(info, flush=True)


if __name__ == "__main__":
    main()
