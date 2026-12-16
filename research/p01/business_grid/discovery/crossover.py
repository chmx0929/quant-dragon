"""固定风险股池的三层网格。在独立进程注入候选，不接入业务或调度代码。"""

import argparse
import json
from contextlib import contextmanager
from unittest.mock import patch
import pandas as pd
import numpy as np
from .. import (
    audit,
    by_strategy as ds,
    design,
    events,
    extensions,
    full_cross as fc,
    halt,
    search,
    summarize,
)
from ..settings import OUT, require, COST
from . import metrics, priority, pool
from .common import ROOT, init, table

DIR = ROOT / "cross_warm"
CORE = ("online", "priority", "strict")
MODES = (*priority.VARIANTS, "online", "overlay")


# 此处 overlay 指只去掉多头概念门的原行业。退出时仍读取行业指数。
def choice(a, mode):
    if mode in ("online", "overlay"):
        d = a.df
        mask = d.online if mode == "online" else d.ogain.ge(0)
        q = d.loc[mask, ["sid", "ogain", "ostrength", "orising"]].copy()
        q.columns = ["k", "gain", "strength", "rising"]
        return q
    if mode not in priority.VARIANTS:
        raise ValueError(mode)
    q = pd.read_parquet(priority.DIR / f"{a.book}_{mode}.parquet")
    if mode not in ("income", "theme"):
        require(
            (q.link & (q.other_n > 0) & (q.age > 0) & (q.age <= 120)).all(), "同群缺失"
        )
        require(np.array_equal(a.obs.rel[q.index, 0], q.wave), "同群不一致")
    return q


def apply_cut(x, flags):
    # 延迟买点在确认日重验已知风险，不读取后一天的新公告。
    from research.p01.roles import policy

    t, j = x.signals.T
    for gate, lag in enumerate(policy.DELAY):
        if lag > 0:
            bad = flags[t + lag, j]
            x.buy_args[5][bad, gate] = -1
    return x


@contextmanager
def scope(a, flags, name):
    root = DIR / name
    excluded = getattr(flags, name)

    def universe(a, mode):
        q = choice(a, mode)
        xy = a.df.loc[q.index, ["t", "j"]].to_numpy(int)
        return q.loc[~excluded[xy[:, 0], xy[:, 1]]]

    original = events.tape

    def tape(a, mode, stock=False):
        return apply_cut(original(a, mode, stock), excluded)

    with (
        patch.object(events, "universe", universe),
        patch.object(events, "tape", tape),
        patch.object(ds, "LAYERS", root / "by_strategy"),
        patch.object(fc, "FOLDER", root / "tmp"),
        patch.object(search, "GRID", root / "control"),
        patch.object(extensions, "ROOT", root / "control"),
    ):
        yield root


def validate(a, mode, name, root):
    gold = pd.read_csv(ROOT / "fixed/summary.csv")
    row = gold[
        (gold.algo == ("sector" if mode == "overlay" else mode))
        & (gold.book == a.book)
        & (gold.market == "full")
        & (gold.pool == name)
    ].iloc[0]
    x = events.tape(a, mode)
    h, o = audit.trace(x)
    stats = audit.summary(h, o)
    require(
        abs(stats["equity"] - row.equity) < 1e-9 and stats["n"] == row.n,
        "固定坐标与另一引擎不一致",
    )
    table(root / "fixed" / (mode + "_" + a.book + ".csv"), o)


def parse_results(root, modes):
    records = []
    winners = []
    for mode in modes:
        folder = root / "by_strategy" / mode
        summary = json.loads((folder / "summary.json").read_bytes())
        ver = json.loads((folder / "verified.json").read_bytes())
        require(
            summary["version"] == ver["version"]
            and summary["stocks"] == 6561
            and summary["total"] == 6561 * 112616 * 3250,
            "覆盖不足",
        )
        records.append(
            {k: summary[k] for k in ("mode", "total", "stocks", "evaluated")}
            | dict(cpu_checked=ver["coordinates"])
        )
        z = pd.read_csv(folder / "verified.csv")
        z["algo"] = mode
        winners.append(z)
    table(root / "totals.csv", pd.DataFrame(records))
    result = pd.concat(winners, ignore_index=True)
    table(root / "winners.csv", result)
    return result


def evaluate(a, root, modes, control):
    if control:
        records = []
        for mode in modes:
            z = pd.read_csv(root / f"control/strategy_{a.book}_{mode}/winners.csv")
            z["algo"] = mode
            records.append(z)
        winners = pd.concat(records, ignore_index=True)
    else:
        winners = parse_results(root, modes)
    loc = root / ("transfer_fixed" if control else "transfer")
    b, s = design.grid("strategy")
    stats = []
    # 各策略自行选参与完全相同坐标互换，两条结果分开保存。
    for mode in modes:
        x = events.tape(a, mode, stock=True)
        for w in winners.itertuples():
            bid, sid = int(w.buy_id), int(w.sell_id)
            buy = b[bid].copy()
            buy[7:] = fc.STOCKS[int(w.stock_id)]
            h, o = audit.trace(x, buy, s[sid])
            val, paths = summarize.evaluate(x, buy[None, :], s[None, sid], daily=True)
            audit.verify_summary(val[0], h, o)
            require(np.allclose(h.nav, paths[0], rtol=0, atol=1e-9), "每日复利不一致")
            limited = halt.stopped(h, o)
            if mode == w.algo:
                require(abs(h.nav.iat[-1] - w.equity) < 1e-9, "最优复算偏差")
                folder = loc / mode / w.choice
                if mode not in ("online", "overlay") and len(o):
                    fields = [
                        "day",
                        "code",
                        "k",
                        "basis",
                        "financial",
                        "audited",
                        "clear",
                        "other_n",
                        "other",
                        "rho1",
                        "rho2",
                        "peer1",
                        "peer2",
                        "period",
                        "announced",
                        "bz_item",
                        "sales_rank",
                        "comparables",
                        "age",
                    ]
                    o = o.merge(
                        x.df[fields].rename(columns={"day": "signal"}),
                        on=["signal", "code"],
                        how="left",
                        validate="one_to_one",
                    )
                table(folder / "daily.csv", h)
                table(folder / "orders.csv", o)
            heavy, _ = audit.trace(x, buy, s[sid], cost=2 * COST)
            summary = metrics.split(h, o)
            stats.append(
                dict(
                    trained=w.algo,
                    algo=mode,
                    choice=w.choice,
                    stock_id=int(w.stock_id),
                    buy_id=bid,
                    sell_id=sid,
                    limited=limited["limited_equity"],
                    double_cost=float(heavy.nav.iat[-1]),
                    **summary,
                )
            )
    table(loc / "summary.csv", pd.DataFrame(stats))


def run(opt):
    init()
    a = events.assets()
    events.with_book(a, opt.book)
    flags = pool.load(a.p)
    with scope(a, flags, opt.pool) as root:
        b, s = design.grid("strategy")
        # 保留最初 96 笔对照作统一 GPU 计数阈值。重新排名的收益与回撤另按同风险池比较。
        benchmark = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"]
        modes = opt.modes
        if opt.task == "cpu":
            for mode in modes:
                validate(a, mode, opt.pool, root)
                extensions.compact(a, mode, b, s, benchmark)
        if opt.task == "gpu":
            require(opt.book == "base", "三层大网格仅用基准波段定义")
            dev = ds.StrategyDevice()
            try:
                for mode in modes:
                    validate(a, mode, opt.pool, root)
                    ds.process(a, dev, mode, opt.limit)
                    summarize.extract(a, mode, inspection=bool(opt.limit))
            finally:
                dev.close()
        if opt.task in ("compare", "control"):
            evaluate(a, root, modes, opt.task == "control")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["gpu", "cpu", "compare", "control"])
    parser.add_argument(
        "--pool",
        default="all",
        choices=("pool", "all", "repaired", "repaired_pct", "conservative"),
    )
    parser.add_argument("--modes", nargs="+", choices=MODES, default=CORE)
    parser.add_argument("--book", choices=("base", "quick", "long"), default="base")
    parser.add_argument("--limit", type=int, default=0)
    run(parser.parse_args())
