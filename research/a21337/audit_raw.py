"""从冻结的逐日原价、状态和复权因子重建整个收盘模型。只读历史，不连接数据源或生产账户。"""

import argparse
import json
from functools import lru_cache
import time

import numpy as np
import pandas as pd
from numba import set_num_threads
from threadpoolctl import threadpool_limits

from research.a21337.tuned2026 import spec as cfg
from research.a21337.tuned2026 import model
from research.p01.verify_online import PRICE, HASH, digest
from research.p01.business_grid.discovery.warmup import DIR
from .common import OUT, load


def audit(step=1):
    assert digest(PRICE) == HASH
    with np.load(PRICE, allow_pickle=False) as p:
        a = {
            name: p[name]
            for name in (
                "days",
                "codes",
                "open",
                "high",
                "low",
                "close",
                "pre_close",
                "amount",
                "pct_chg",
                "factor",
                "valid",
                "delisted",
                "listed",
                "ceiling",
                "floor",
                "halted",
            )
        }
    ref = {
        k: load("recent", k)
        for k in (
            "graph_days",
            "graph_codes",
            "members",
            "valid",
            "eligible",
            "picks",
            "features",
        )
    }
    market = pd.read_csv(OUT / "recent/market.csv", dtype={"day": str})
    assert market.day.tolist() == ref["graph_days"].tolist()
    codes = a["codes"]
    assert np.array_equal(codes, ref["graph_codes"])
    dates = a["days"]
    warm = DIR / "limits.npz"
    assert digest(warm) == json.loads((DIR / "manifest.json").read_bytes())["sha256"]
    with np.load(warm, allow_pickle=False) as prior:
        n = len(prior["days"])
        assert np.array_equal(prior["days"], dates[:n]) and np.array_equal(
            prior["codes"], codes
        )
        a["ceiling"][:n] = prior["high"]
        a["floor"][:n] = prior["low"]
    master = pd.DataFrame(
        dict(
            list_date=dates[a["listed"]],
            name=codes,
            delist_date=np.where(
                a["delisted"].any(axis=0), dates[a["delisted"].argmax(axis=0)], ""
            ),
        ),
        index=codes,
    )
    # 这里仅重建主板输入。全市场的情绪与涨停数来自每日独立冻结记录。
    stub = pd.DataFrame({"limit": ["U"], "limit_times": [1]})

    @lru_cache(maxsize=cfg.HISTORY_DAYS)
    def raw(i):
        fields = {
            k: a[k][i]
            for k in (
                "open",
                "high",
                "low",
                "close",
                "pre_close",
                "amount",
                "pct_chg",
                "halted",
            )
        }
        return pd.DataFrame(
            dict(
                **fields,
                day=dates[i],
                adj_factor=a["factor"][i],
                st=~a["valid"][i],
                up_limit=a["ceiling"][i],
                down_limit=a["floor"][i],
            ),
            index=codes,
        )

    start = time.perf_counter()
    diff = dict(market=0, members=0, valid=0, features=0, ranks=0, signals=0)
    fields = [0, 2, 4, 5, 6, 7, 8, 9, 12, 14, 15, 19, 25, 28, 29, 30, 32, 33]
    total = 0
    largest = 0.0
    max_count = 0
    for t in range(0, len(market), step):
        row = market.iloc[t]
        i = int(dates.searchsorted(row.day))
        cal = dict(day=row.day, sessions=dates[: i + 1].tolist())
        data = {dates[u]: raw(u) for u in range(i + 1 - cfg.HISTORY_DAYS, i + 1)}
        panel = model.build(cal, data, master, stub)
        panel.market.update(sentiment=int(row.score), limit_up=int(row["count"]))
        orig = dict(
            sentiment=int(row.score),
            limit_up=int(row["count"]),
            **{k: row[k] for k in ("market_vol", "advance", "above20")},
        )

        def same(k):
            return np.isclose(orig[k], panel.market[k], atol=1e-9, rtol=1e-9)

        assert same("market_vol") and same("advance"), row.day
        delta = abs(orig["above20"] - panel.market["above20"])
        largest = max(largest, delta)
        max_count = max(max_count, round(delta * panel.market["market_size"]))
        flags = dict(
            market=int(not all(same(k) for k in ("market_vol", "advance", "above20"))),
            members=int(np.any(panel.members != ref["members"][t], axis=1).sum()),
            valid=int((panel.valid != ref["valid"][t]).sum()),
            features=int(
                (
                    panel.valid
                    & ~np.all(
                        np.isclose(
                            panel.features[:, fields],
                            ref["features"][t][:, fields],
                            atol=1e-5,
                            rtol=1e-6,
                            equal_nan=True,
                        ),
                        axis=1,
                    )
                ).sum()
            ),
            ranks=0,
            signals=int(model.branch(orig) != model.branch(panel.market)),
        )
        for leg in cfg.BRANCHES.values():
            idx, _, _ = model.rank(
                panel.features, ref["eligible"][t] & panel.valid, leg
            )
            flags["ranks"] += int(idx != ref["picks"][leg.buy, t])
        if any(v for k, v in flags.items() if k != "market") and (
            sum(diff.values()) < 30 or flags["ranks"] or flags["signals"]
        ):
            print(row.day, flags, flush=True)
        for k, value in flags.items():
            diff[k] += value
        total += 1
        if total in (1, 10) or total % 150 == 0:
            print(total, round(time.perf_counter() - start, 1), diff, flush=True)
    print(
        "checked",
        total,
        diff,
        "max breadth delta",
        largest,
        "stocks",
        max_count,
        flush=True,
    )
    assert not any(value for key, value in diff.items() if key != "market")
    return diff


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--step", type=int, default=1)
    set_num_threads(8)
    with threadpool_limits(limits=2, user_api="blas"):
        audit(cli.parse_args().step)
