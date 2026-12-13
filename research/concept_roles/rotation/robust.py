"""按备选建群参数和参考昨收重建历史事件，另做开盘价格及受阻压力。只写研究复核结果。"""

from __future__ import annotations

import argparse
from copy import copy
import gc
from math import sqrt
from unittest.mock import patch
import pickle

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from research.subjective.corelab import pricing, auction
from research.subjective.corelab.common import reprice
from research.p01.roles import portfolio, group, report, study, frontier
from . import candidates, diagnostics, features, evidence, pools
from .common import (
    DATA,
    OUT,
    END,
    POOLS,
    COST,
    PERIODS,
    panel,
    digest,
    read,
    save,
    window,
)
from .stats import Result

FOLDER = OUT / "robust"
RULES = [
    (0, 0, 0),
    (1, 0, 0),
    (0, 0, 1),
    (0, 0, 2),
    (0, 0, 6),
    (0, 0, 7),
    (0, 0, 8),
    (0, 0, 10),
    (0, 6, 0),
    (0, 8, 0),
    (0, 25, 0),
    (0, 25, 8),
    (0, 25, 19),
    (0, 25, 39),
    (9, 8, 19),
    (9, 0, 0),
    (1, 25, 19),
    (3, 25, 19),
    (0, 6, 19),
]
OTHER = [
    (0, 0, 0),
    (0, 25, 0),
    (0, 25, 39),
    (0, 25, 19),
    (1, 25, 19),
    (12, 25, 19),
    (12, 25, 24),
]
CHOICES = {"standard": RULES, "no_concept": OTHER}
VARIANTS = {
    "corr25": dict(threshold=0.25),
    "corr35": dict(threshold=0.35),
    "look40": dict(lookback=40),
    "look80": dict(lookback=80),
    "size20": dict(width=20),
    "size40": dict(width=40),
}


def joint_metrics(x, tests, name):
    frame = pd.DataFrame([report.describe(x.mode, x.source, s) for s in tests])
    u = portfolio.tests_for(x, tests)
    tables = [frame]
    for phase in ("full", "train", "screen", "review", "short"):
        n = portfolio.batch(x.items, u, *window(x.p, *PERIODS[phase]), sqrt(1 - COST))
        df = pd.DataFrame(n, columns=portfolio.FIELDS)
        df["win"] = df.wins / df.closed.replace(0, np.nan)
        tables.append(df.add_prefix(phase + "_"))
    return pd.concat(tables, axis=1).assign(test=name)


def evaluate(p, z, a, src, name, subjects, tables=None, collect=None):
    info = candidates.library(p, src, tables)
    rows = []
    for key, rule in subjects.items():
        view = diagnostics.adjusted(z, key)
        case = f"{key}-{src}"
        book = candidates.book(view, info, rule)
        values = diagnostics.measure(view, info, book[None], [rule])
        rows.append(values.assign(test=name, case=case, mode="independent", source=src))
        if collect is not None:
            collect[case] = evidence.expose(view, info, rule, *window(p), book=book)
    if tables is None:
        reg = group.registry(p, src)
    else:
        with patch.object(pools, "load", return_value=tables):
            reg = group.registry(p, src)
    for mode, tests in CHOICES.items():
        x = portfolio.setup(p, a, reg, mode)
        rows.append(joint_metrics(x, tests, name))
        if mode == "standard":
            for low in (5.0, 5.5, 6.5):
                y = frontier.modified(x, low)
                trials = [(0, 25, k) for k in (0, 19, 39)]
                block = joint_metrics(y, trials, name)
                block["case"] = [frontier.tag(src, low, v[-1]) for v in trials]
                block["low"] = low
                rows.append(block)
        if collect is not None:
            for spec in tests:
                collect[report.tag(mode, src, spec)] = portfolio.single(
                    x, spec, *window(p)
                )
    return pd.concat(rows, ignore_index=True)


def changed_rows(original, alternative):
    a = original.set_index(["confirmed", "start", "group", "code"])["mask"]
    b = alternative.set_index(["confirmed", "start", "group", "code"])["mask"]
    if a.index.has_duplicates or b.index.has_duplicates:
        raise ValueError("同日同起点同组的股票重复")
    return dict(
        old=len(a),
        new=len(b),
        common=len(a.index.intersection(b.index)),
        identical=int((a == b.reindex(a.index)).sum()),
    )


def rebuild(p, subjects, variants):
    z = features.prepare(p)
    a = portfolio.make_inputs(p, END)
    rows = []
    audit = []
    for src in POOLS:
        if "base" in variants:
            rows.append(evaluate(p, z, a, src, "base", subjects))
        _, old = pools.load(p, src)
        for key, args in variants.items():
            if key == "base":
                continue
            with threadpool_limits(limits=1, user_api="blas"):
                w, r, m = pools.detect(p, src, **args)
            summary = dict(source=src, test=key, n_waves=len(w), **changed_rows(old, r))
            audit.append(summary)
            print(summary, flush=True)
            rows.append(evaluate(p, z, a, src, key, subjects, (w, r)))
            del w, r
            gc.collect()
    return pd.concat(rows, ignore_index=True), audit


def price(variants=False):
    study.check_lock()
    p = panel(END)
    subjects = diagnostics.subjects()
    if variants:
        d, details = rebuild(p, subjects, VARIANTS)
        save(FOLDER / "pools.json", details)
        d.to_csv(FOLDER / "pools.csv", index=False, encoding="utf-8-sig")
        return
    version = pricing.vintage(p)
    print("vintage", version, flush=True)
    f, n, diff = pricing.factor_from_ref(p)
    diff.to_csv(FOLDER / "factor_outliers.csv", index=False, encoding="utf-8-sig")
    if diff.empty:
        (FOLDER / "factor_outliers.csv").write_text(
            "date,stock,prev,previous_factor,factor,ref,delta,bps\n",
            encoding="utf-8-sig",
        )
    d, _ = rebuild(p, subjects, {"base": {}})
    p.factor = f
    reprice(p)
    alt, changes = rebuild(p, subjects, {"ref": {}})
    pd.concat([d, alt], ignore_index=True).to_csv(
        FOLDER / "price.csv", index=False, encoding="utf-8-sig"
    )
    save(
        FOLDER / "price.json",
        dict(
            version=version,
            actions=n,
            outliers=len(diff),
            changes=changes,
            note="P01 旧候选和普通卖点固定，重算角色、成交收益、持有回撤。独立策略全面重建。",
        ),
    )


def executions(accounts):
    rows = []
    for name, v in accounts.items():
        for q in v.orders.itertuples():
            for side in ("entry", "exit"):
                d = getattr(q, side)
                if not d:
                    continue
                raw = getattr(q, side + "_raw")
                if not np.isfinite(raw) or raw <= 0:  # 退市剩余价值归零，没有开盘撮合
                    continue
                rows.append(
                    dict(
                        case=name,
                        day=d,
                        code=q.code,
                        side=side,
                        raw=raw,
                        proxy="未覆盖",
                        official="未覆盖",
                    )
                )
    return pd.DataFrame(rows)


def confirm_auctions(p, frame):
    proxy = DATA / "auction/auction_o.pkl"
    base = DATA.parent / "reports/v7_auction_execution/opening_matches"
    inputs = {}
    blocked = {}
    if proxy.is_file():
        inputs["proxy"] = digest(proxy)
        with proxy.open("rb") as f:
            prices = pickle.load(f)
        for i, r in enumerate(frame.itertuples()):
            if prices.get(r.day):
                q = prices[r.day].get(r.code, {})
                frame.at[i, "proxy"] = auction.check(q.get("o"), q.get("vol"), r.raw)
        blocked["proxy"] = auction.rejected(p, prices)
        inputs["proxy_sessions"] = sum(
            bool(prices.get(day)) for day in p.days[p.pos[PERIODS["full"][0]] :]
        )
        del prices
    if (base / "manifest.json").is_file():
        meta = read(base / "manifest.json")
        inputs["manifest"] = digest(base / "manifest.json")
        coverage = np.array([p.col[c] for c in meta["codes"] if c in p.col], np.int32)
        blocked["official"] = np.zeros_like(p.valid)
        hits = 0
        for day in p.days[p.pos[PERIODS["full"][0]] :]:
            if day not in meta["files"]:
                continue
            path = base / f"{day}.parquet"
            if digest(path) != meta["files"][day]:
                raise ValueError(f"竞价档案指纹异常 {day}")
            table = pd.read_parquet(path).set_index("ts_code").to_dict("index")
            hits += 1
            d = p.pos[day]
            compare = {}
            for j in coverage[np.isfinite(p.open[d, coverage])]:
                code = p.codes[j]
                q = table.get(code, {})
                status = auction.check(q.get("price"), q.get("vol"), p.open[d, j])
                compare[code] = status
                blocked["official"][d, j] = status != "一致"
            ix = frame.day == day
            frame.loc[ix, "official"] = (
                frame.loc[ix, "code"].map(compare).fillna("未覆盖")
            )
        inputs.update(official_sessions=hits, official_codes=len(coverage))
    for k, mask in blocked.items():
        inputs[k + "_blocked"] = int(mask.sum())
    return blocked, inputs


def fills():
    study.check_lock()
    p = panel(END)
    subjects = diagnostics.subjects()
    accounts = {}
    for source in POOLS:
        for k in subjects:
            name = f"{k}-{source}"
            accounts[name] = Result.load(diagnostics.FOLDER / name)
        for mode, tests in CHOICES.items():
            for spec in tests:
                name = report.tag(mode, source, spec)
                if not (report.ACCOUNTS / name / "nav.csv").exists():
                    continue
                accounts[name] = Result.load(report.ACCOUNTS / name)
        for low in (5.0, 5.5, 6.5):
            for k in (0, 19, 39):
                name = frontier.tag(source, low, k)
                accounts[name] = Result.load(frontier.FOLDER / name)
    table = executions(accounts)
    blocked, inputs = confirm_auctions(p, table)
    table.to_csv(FOLDER / "executions.csv", encoding="utf-8-sig", index=False)
    summaries = []
    for (case, side), t in table.groupby(["case", "side"]):
        counts = dict(case=case, side=side, n=len(t))
        for field in ("proxy", "official"):
            for val, label in [
                ("一致", "match"),
                ("价格差异", "diff"),
                ("无有效记录", "missing"),
                ("未覆盖", "outside"),
            ]:
                counts[field + "_" + label] = int((t[field] == val).sum())
        summaries.append(counts)
    pd.DataFrame(summaries).to_csv(
        FOLDER / "executions_summary.csv", encoding="utf-8-sig", index=False
    )
    save(FOLDER / "auction.json", inputs)
    print("auction", inputs, flush=True)
    tables = []
    for name, mask in blocked.items():
        alt = copy(p)
        alt.buy = p.buy & ~mask
        alt.sell = p.sell & ~mask
        z = features.prepare(alt)
        a = portfolio.make_inputs(alt, END)
        for src in POOLS:
            tables.append(evaluate(alt, z, a, src, "block_" + name, subjects))
        del a, z, alt
    pd.concat(tables, ignore_index=True).to_csv(
        FOLDER / "auction.csv", encoding="utf-8-sig", index=False
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("reference", "alternatives", "auction"))
    opts = parser.parse_args()
    FOLDER.mkdir(exist_ok=True)
    if opts.action == "auction":
        fills()
    else:
        price(opts.action == "alternatives")
