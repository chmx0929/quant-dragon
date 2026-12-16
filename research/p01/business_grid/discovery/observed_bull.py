"""以另一来源的真实历史标签检验 P01 因档案缺失而关闭多头交易的幅度。"""

from time import perf_counter
from unittest.mock import patch
import json
import numpy as np
import pandas as pd
from config import v7
from online.p01.roles_market import bull
from . import guarded, structural, panel, membership_source as ms
from .common import init, dump, table, digest
from ..settings import require, OUT

DIR = guarded.DIR / "historical_groups"
SOURCES = ("dc", "tdx", "kpl")
LAGS = (1, 5, 21)


def matching(p, sector, name, minimum):
    folder = ms.DIR / name
    stats = json.loads((folder / "stats.json").read_bytes())
    for k, v in stats["digest"].items():
        require(digest(folder / k) == v, "成员库变化")
    coverage = pd.read_parquet(folder / "coverage.parquet")
    members = pd.read_parquet(
        folder / "members.parquet", columns=["trade_date", "k", "con_code"]
    )
    ok = coverage[coverage.covered & coverage.observed.ge(minimum)][
        ["trade_date", "k", "observed"]
    ]
    require(not ok.duplicated(["trade_date", "k"]).any(), "同一日存在多个同名代码")
    obs = members.groupby(["trade_date", "k"], sort=False).size()
    expected = ok.merge(
        obs.rename("count").reset_index(),
        on=["trade_date", "k"],
        how="left",
        validate="one_to_one",
    )
    require(expected.observed.eq(expected["count"]).all(), "实际成分与目录数字不符")
    codes = sector.code.unique()
    sel = members[members.con_code.isin(codes)].merge(
        ok, on=["trade_date", "k"], validate="many_to_one"
    )
    sel["fetched"] = sel.trade_date.map(p.pos)
    require(sel.fetched.notna().all(), "来源日期缺失")
    mapped = []
    for lag in LAGS:
        q = sector.merge(
            sel.assign(t=sel.fetched + lag),
            left_on=["t", "code"],
            right_on=["t", "con_code"],
        )
        require(
            (q.fetched + lag == q.t).all() and (q.trade_date < q.day).all(),
            "成分使用过早",
        )
        mapped.append(q.assign(lag=lag, provider=name))
    coverage = ok.groupby("trade_date").k.nunique().rename(name)
    return pd.concat(mapped, ignore_index=True), coverage


def market_state(close, keys):
    result = []
    for t, k in keys:
        q = close[t - 56 : t, k]
        high = bool(
            len(q) == 56
            and np.isfinite(q).all()
            and (q[-7:].sum() / 7 > q[-28:].sum() / 28 > q.sum() / 56)
        )
        require(high == bull(close[:, k], t), "原多头函数不符")
        result.append(high)
    return result


def policies(base, votes):
    result = []
    bull_days = base.bull.to_numpy(bool)
    per = pd.MultiIndex.from_frame(base[["t", "j"]])
    for lag in LAGS:
        passed = votes[votes.bullish & votes.lag.eq(lag)]
        consensus = passed.groupby(["t", "j", "k"]).provider.nunique().reset_index()
        choose = {"any": passed, "joint": consensus[consensus.provider >= 2]}
        choose.update({name: passed[passed.provider == name] for name in SOURCES})
        for key, matched in choose.items():
            allow = per.isin(pd.MultiIndex.from_frame(matched[["t", "j"]]))
            label = "ext_" + key + "_" + str(lag)
            result.append(base[~bull_days | allow].assign(algo=label))
    return result


def main():
    init()
    tic = perf_counter()
    with guarded.active(), patch.object(structural, "FOLDER", DIR):
        a = panel.assets()
        require(v7.CONCEPT_POOL_MIN_MEMBERS == 50, "原门槛变更")
        q = structural.source()
        base = q[q.algo == "sector"].copy()
        x = base.loc[base.bull, ["day", "code", "t", "j"]].copy()
        panels = []
        coverage = []
        for name in SOURCES:
            v, dates = matching(a.p, x, name, v7.CONCEPT_POOL_MIN_MEMBERS)
            panels.append(v)
            coverage.append(dates)
            print(name, len(v), round(perf_counter() - tic, 2), flush=True)
        obs = pd.concat(panels, ignore_index=True)
        unique = obs[["t", "k"]].drop_duplicates().copy()
        close = np.load(OUT / "concept_close.npy")
        names = pd.read_csv(OUT / "concepts.csv", dtype={"first": str})
        require(
            names.k.tolist() == list(range(323)) and close.shape == (a.stop, 323),
            "指数变更",
        )
        unique["bullish"] = market_state(close, unique.to_numpy(int))
        z = obs.merge(unique, on=["t", "k"], validate="many_to_one").merge(
            names[["k", "first", "name"]], on="k", validate="many_to_one"
        )
        require((z["first"] <= z.trade_date).all(), "指数尚不存在")
        table(DIR / "matched.csv", z)
        table(
            DIR / "available.csv",
            pd.concat(coverage, axis=1)
            .fillna(0)
            .astype(int)
            .sort_index()
            .reset_index(),
        )
        ctrl = q[
            q.algo.isin(
                [
                    "online",
                    "sector",
                    "refill_priority",
                    "recent_priority",
                    "industry_priority",
                ]
            )
        ]
        all_plans = pd.concat([ctrl, *policies(base, z)], ignore_index=True)
        require(not all_plans.duplicated(["algo", "t", "j"]).any(), "重复入选")
        table(DIR / "proposals.parquet", all_plans)
        structural.run(a, all_plans)
        cmp = pd.read_csv(DIR / "comparison.csv")
        orig = pd.read_csv(guarded.DIR / "structural/comparison.csv")
        first = ctrl.algo.unique()
        columns = ["equity", "dd", "n", "w", "signals", "bull_signals", "bull_entries"]
        for name in first:
            require(
                np.allclose(
                    cmp[cmp.algo == name][columns], orig[orig.algo == name][columns]
                ),
                "对照漂移",
            )
        dump(
            DIR / "links.json",
            dict(
                names=len(names),
                minimum=v7.CONCEPT_POOL_MIN_MEMBERS,
                files={
                    k: digest(DIR / k)
                    for k in (
                        "available.csv",
                        "matched.csv",
                        "proposals.parquet",
                        "audit.json",
                    )
                },
            ),
        )
        print(cmp[cmp.begin == 2025].round(4).to_string(index=False), flush=True)


if __name__ == "__main__":
    main()
