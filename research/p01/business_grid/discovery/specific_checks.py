"""逐笔检查附加主题条件下的公司、同伴与时点证据，保留同场景按月重选的变动。"""

from time import perf_counter
from unittest.mock import patch
import argparse
import json
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits
from . import (
    link_check as lk,
    period_bank as pb,
    roster_semantics,
    specific_backtest as sb,
    specific_rules as sr,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = sr.DIR.parent / "checks"
FOCUS = (0, 1, 2, 26, 36)
PLANS = ("r44232", "r44665", "c105")


def datasets():
    root = sb.DIR
    summary = json.loads((root / "audit.json").read_bytes())
    names, links = sb.library(sr.DIR)
    require(summary["done"] == len(names), "情形未重算")
    items = []
    for idx in range(len(names)):
        source = root / str(idx)
        path = source / "orders.parquet"
        meta = json.loads((source / "completed.json").read_bytes())
        require(digest(path) == meta["files"][path.name], "成交记录变化")
        x = pd.read_parquet(path)
        require(x.id.eq(idx).all(), "情形与下单规则错位")
        items.append(x.rename(columns={"id": "variant", "algo": "policy"}))
    return pd.concat(items, ignore_index=True), links


def evidence(a, trades, maps):
    q, z, h, x = sr.inputs()
    selected = trades[trades.entry.ne("")].drop_duplicates(["variant", *lk.KEY])
    data = selected[["variant", *lk.KEY]].merge(
        z[lk.KEY + ["row"]].reset_index(names="link"),
        on=lk.KEY,
        validate="many_to_one",
        how="left",
    )
    require(
        data.link.notna().all()
        and np.array_equal(maps[data.variant, data.row], data.link),
        "归属未进入当时映射",
    )
    unique = data.drop_duplicates(lk.KEY).link.to_numpy()
    raw = z.iloc[unique].reset_index(drop=True).copy()
    raw[["wave", "role", "age"]] = q.loc[raw.row, ["wave", "role", "age"]].to_numpy()
    with threadpool_limits(1):
        ledger = lk.records(a, raw)
    combined = pd.concat(
        [
            raw[lk.KEY],
            h.iloc[unique].reset_index(drop=True),
            x.iloc[unique].reset_index(drop=True),
        ],
        axis=1,
    )
    require(
        len(ledger) == len(raw) and (ledger.last_input < ledger.signal).all(),
        "行情或收入归属数有误",
    )
    return ledger, combined


def audit():
    tick = perf_counter()
    batch, maps = datasets()
    key = batch.variant.astype(str)
    batch["algo"] = "spec" + key + "_" + batch.policy
    with pb.assets(False) as b:
        ledger, combined = evidence(b.a, batch, maps)
        require(not b.a.risk.all[batch.t, batch.j].any(), "风险门漏单")
        filled = batch[batch.entry.ne("")]
        require(
            not b.a.risk.morning[filled.t.to_numpy() + 1, filled.j].any(),
            "隔夜否决漏单",
        )
    approved = filled.merge(
        ledger,
        on=[*lk.KEY, "signal", "code", "clear", "verified"],
        how="left",
        validate="many_to_one",
    )
    require(
        len(approved) == len(filled) and approved.peer_count.notna().all(),
        "同群或业务记录缺失",
    )
    details = approved.merge(combined, on=lk.KEY, validate="many_to_one")
    focus = batch[batch.variant.isin(FOCUS) & batch.policy.isin(PLANS)]
    keys = focus[focus.entry.ne("")][lk.KEY].drop_duplicates()
    main = keys.merge(ledger, on=lk.KEY, validate="one_to_one")
    only = details[details.variant.isin(FOCUS) & details.policy.isin(PLANS)]
    for filename, frame in (
        ("all_orders.parquet", batch),
        ("all_ledger.csv", ledger),
        ("all_proof.parquet", details),
        ("orders.parquet", focus),
        ("ledger.csv", main),
        ("proof.parquet", only),
    ):
        table(DIR / filename, frame)
    out = details.assign(
        scope=details.known1.gt(0),
        marker=details.known1.gt(0) & details.listed1,
        reply=details.answer730.eq(2),
        disputed=details.answer730.eq(3),
        external=details.support1.ge(1),
        backed=details.linked_firms.gt(0),
    )
    view = (
        out.groupby(["variant", "label", "policy", "begin"])
        .agg(
            entries=("entry", "size"),
            direct=("verified", "sum"),
            exceptions=("override", "sum"),
            listed=("marker", "sum"),
            scope=("scope", "sum"),
            positive=("reply", "sum"),
            disputed=("disputed", "sum"),
            external=("external", "sum"),
            anchored=("backed", "sum"),
        )
        .reset_index()
    )
    table(DIR / "coverage.csv", view)
    dump(
        DIR / "audit.json",
        dict(
            signals=len(batch),
            unique=len(ledger),
            focus=len(main),
            direct=int(main.verified.sum()),
            files={
                s: digest(DIR / s)
                for s in (
                    "all_orders.parquet",
                    "all_ledger.csv",
                    "all_proof.parquet",
                    "orders.parquet",
                    "ledger.csv",
                    "proof.parquet",
                    "coverage.csv",
                )
            },
        ),
    )
    print(
        "checked",
        len(batch),
        len(ledger),
        len(main),
        int(main.verified.sum()),
        round(perf_counter() - tick, 1),
        flush=True,
    )


def main():
    init()
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=("audit", "review"))
    if parser.parse_args().task == "audit":
        audit()
    else:
        with patch.object(roster_semantics.roster_audit, "outpath", lambda _: DIR):
            roster_semantics.review("specificity")
        data = pd.read_parquet(DIR / "annotated.parquet")
        summary = (
            data.groupby(["variant", "label", "policy", "begin", "relation"])
            .size()
            .rename("orders")
            .reset_index()
        )
        table(DIR / "relations.csv", summary)


if __name__ == "__main__":
    main()
