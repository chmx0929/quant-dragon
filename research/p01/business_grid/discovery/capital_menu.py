"""同样的模板引入逐笔资金流衍生变量。在每对规则上保持价格窗口、开盘和卖点不变。"""

from contextlib import contextmanager
from unittest.mock import patch
from time import perf_counter
import argparse
import numpy as np
import pandas as pd
from . import (
    adaptive,
    allocations,
    bank,
    blend_grid as bg,
    flow,
    gate_pairs as gp,
    gross,
    recipes,
    routes,
    truncate,
)
from .common import init, dump, table, digest
from ..settings import require

LABEL = "capital"
GROUPS = ("all", "new", "fund_model", "frozen", "fund_rules", "proof")


def root():
    return gross.DIR / "switch" / LABEL


def details(a):
    old = bank.library(["lagged", "warm", "locked"], recipes.markets(a.market)[0])
    new = old.copy()
    new["kind"] = new.kind.replace(
        {"warm": "fund_warm", "locked": "fund_locked", "lagged": "flow"}
    )
    for before, after in zip(
        ("lagged", "warm", "locked"), ("flow", "fund_warm", "fund_locked"), strict=True
    ):
        for name in old["mode"].unique():
            raw = pd.read_csv(bg.entries(name, "all", before) / "rules.csv")
            x = pd.read_csv(bg.entries(name, "all", after) / "rules.csv")
            if before == "lagged":
                raw["concept_gate"] = raw.concept_gate.map(
                    dict(zip(recipes.THEMES, flow.GATES, strict=True))
                )
                raw["ranking"] = raw.ranking.map(
                    dict(zip(recipes.SORT, flow.SCORES, strict=True))
                )
            require(raw.equals(x), "逐项资金对照的模板含义错位 " + name + " " + after)
    return pd.concat([old, new], ignore_index=True)


def families(spec):
    funds = spec.kind.isin(["flow", "fund_warm", "fund_locked"])
    tech = spec.kind.isin(["flow", "lagged"])
    lock = spec.kind.isin(["locked", "fund_locked"])
    return {
        "全部": spec.kind.notna(),
        "技术": tech,
        "模型": ~tech,
        "冻结": lock,
        "财报支持": spec["mode"].eq("backed"),
        "同群优先": spec["mode"].eq("priority"),
        "只用资金扩展": funds,
        "资金模型": funds & ~tech,
        "资金规则": funds & tech,
        "不加资金": ~funds,
        "冻结资金模型": lock & funds,
        "资金及财报": funds & spec["mode"].eq("backed"),
    }


def ids(b):
    return {k: np.flatnonzero(v) for k, v in families(b.book).items()}


def flags(spec):
    data = families(spec)
    group = pd.factorize(
        data["技术"].astype(int).astype(str) + "|" + spec.setup, sort=True
    )[0]
    return np.stack(list(data.values())).astype(bool), group, list(data)


def select(b, style):
    key = {
        "all": "全部",
        "new": "只用资金扩展",
        "fund_model": "资金模型",
        "frozen": "冻结资金模型",
        "proof": "资金及财报",
        "fund_rules": "资金规则",
    }[style]
    return np.r_[ids(b)[key], -1].astype(np.int32)


@contextmanager
def active():
    with (
        bg.active("lagged"),
        patch.object(allocations, "pool_ids", ids),
        patch.object(adaptive, "memberships", flags),
        patch.object(gp, "select_ids", select),
    ):
        yield


def controls(b):
    size = len(b.book) // 2
    series = np.broadcast_to(
        np.arange(len(b.book), dtype=np.int32)[:, None], b.picks.shape
    )
    rows = []
    for year in range(2022, 2027):
        start = max(0, b.stamp(str(year) + "0101") - 1)
        summary = bank.summarize(bank.evaluate(b, series, start=start))
        raw = pd.concat([b.book, summary], axis=1)
        orig = raw.iloc[:size].reset_index(drop=True)
        alt = raw.iloc[size:].reset_index(drop=True)
        require(
            np.array_equal(
                orig[["setup", "mode", "entry", "market", "sell", "cap"]],
                alt[["setup", "mode", "entry", "market", "sell", "cap"]],
            ),
            "资金成对实验参数不一致",
        )
        pair = pd.concat([orig.add_prefix("base_"), alt], axis=1)
        pair["observed"] = (pair.n > 0) & (pair.base_n > 0)
        pair["outperform"] = pair.combined.gt(pair.base_combined + 1.0e-10)
        pair["weaker"] = pair.combined.lt(pair.base_combined - 1.0e-10)
        pair["close"] = ~(pair.outperform | pair.weaker)
        pair["begin"] = year
        rows.append(pair)
    raw = pd.concat(rows, ignore_index=True)
    table(root() / "controls.parquet", raw)
    summary = (
        raw.groupby(["kind", "begin"])[["observed", "outperform", "weaker", "close"]]
        .sum()
        .reset_index()
    )
    table(root() / "pairs.csv", summary)
    print(summary.to_string(index=False), flush=True)
    eligible = raw[raw.observed].copy()
    for k in ["equity", "win", "dd", "combined"]:
        eligible[k + "_change"] = eligible[k] - eligible["base_" + k]
    summary = (
        eligible.groupby(["kind", "begin"])
        .agg(
            n=("n", "size"),
            better=("outperform", "sum"),
            median_equity=("equity_change", "median"),
            median_win=("win_change", "median"),
            median_dd=("dd_change", "median"),
            median_score=("combined_change", "median"),
        )
        .reset_index()
    )
    table(root() / "paired.csv", summary)


def results():
    records = []
    for entry in ["calendar", "dynamic", *("pairs_" + k for k in GROUPS)]:
        q = pd.read_csv(root() / entry / "reports.csv")
        q = q[
            q.objective.eq("combined") & q.method.isin(["forward", "fitted", "rolling"])
        ].copy()
        records.append(q.assign(experiment=entry))
    out = pd.concat(records, ignore_index=True)
    table(root() / "results.csv", out)
    print(
        out[out.through.eq(2024)][["experiment", "method", "n", "win", "equity", "dd"]]
        .round(5)
        .to_string(index=False),
        flush=True,
    )
    dump(
        root() / "summary.json",
        dict(
            models=len(pd.read_csv(root() / "experts.csv")),
            results=digest(root() / "results.csv"),
            prefix=digest(root() / "prefix.csv"),
            stat=digest(root() / "controls.parquet"),
        ),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "tasks",
        nargs="*",
        default=[
            "base",
            "controls",
            "calendar",
            "dynamic",
            *GROUPS,
            "verify",
            "results",
        ],
    )
    parser.add_argument("--check", type=int, default=2688)
    opt = parser.parse_args()
    init()
    start = perf_counter()
    with active():
        if "base" in opt.tasks:
            a = bg.sources("lagged")
            spec = details(a)
            b = bank.create(a, spec)
            bank.store_set(b, LABEL, opt.check)
        else:
            b = bank.restore(LABEL)
        for task in opt.tasks:
            print(task, round(perf_counter() - start, 1), flush=True)
            if task == "base":
                continue
            if task == "controls":
                controls(b)
            elif task == "calendar":
                allocations.self_pick(b, root() / task)
            elif task == "dynamic":
                conf, tape = adaptive.compute(b)
                routes.ranked(b, tape, conf, root() / task)
                del conf, tape
            elif task in GROUPS:
                gp.run(b, root() / ("pairs_" + task), task, 96)
            elif task == "verify":
                truncate.audit(b, root(), GROUPS)
            elif task == "results":
                results()
            else:
                raise ValueError(task)


if __name__ == "__main__":
    main()
