"""锁住买卖参数，在同一池内分开测量市场多头缺档、同群及财报要求。"""

import argparse
import pandas as pd
import numpy as np
from .. import events, peers
from ..settings import OUT, require
from . import independent as ind, priority, metrics, pool
from .common import ROOT, init, table

DIR = ROOT / "fixed"
SCENARIOS = (
    "old",
    "announced",
    "prior",
    "pool",
    "by_date",
    "all",
    "repaired",
    "repaired_pct",
    "conservative",
)
PRIMARY = (
    "online",
    "sector",
    "priority",
    "simple",
    "strict",
    "group",
    "clear",
    "theme",
)


def universe(d, peer, book, mode):
    q = pd.read_parquet(priority.DIR / f"{book}_{mode}.parquet")
    z = d.loc[d.index.intersection(q.index)].join(q)
    where = events.stock0(z) & (z.pct > 5.5) & (z.pct <= 9.5) & (z["tail"] <= 0.75)
    z = z.loc[where].copy()
    wave = z.pop("wave")
    role = z.pop("role")
    for j, t, v, m in zip(z.j, z.t, wave, role, strict=True):
        pick, mask = peer.lock(int(t), int(j))
        require(pick == v and (pick < 0 or m == mask), "价格角色不一致")
    return ind.rank(z, peer)


def eligible(q, flags, mode):
    f = getattr(flags, mode)
    return q[~f[q.t.to_numpy(), q.j.to_numpy()]]


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--preview", action="store_true")
    opt = cli.parse_args()
    init()
    p, base = peers.load_panel()
    days = ind.input_series(p)
    names = pd.read_csv(OUT / "concepts.csv").set_index("k").name
    industry = pd.read_csv(
        ind.AUD / "industry_candidates.csv",
        dtype={"day": str},
        float_precision="round_trip",
    )
    old = pd.concat(
        [pd.read_csv(OUT / f) for f in ("fixed.csv", "financial_fixed.csv")]
    ).set_index("mode")
    ref = pd.read_csv(OUT / "risk_view/fixed.csv")
    stock = pd.read_parquet(OUT / "universe.parquet")
    flag = (
        pool.load(p)
        if not opt.preview
        else type("Preview", (), {"old": np.zeros_like(p.valid)})()
    )
    scenarios = SCENARIOS if not opt.preview else ["old"]
    records = []
    accounts = []
    details = []
    tickets = []
    for book in peers.BOOKS:
        peer = ind.Peer(p, peers.waves_for(p, base, book))
        modes = (
            (
                *priority.VARIANTS,
                "online",
                "sector",
                "linked_online",
                "industry_strong",
                "profile",
            )
            if book == "base"
            else ("priority", "strict", "group", "clear", "fresh")
        )
        for mode in modes:
            if mode == "online":
                q = industry[~industry.bull].copy()
            elif mode == "linked_online":
                q = industry[(~industry.bull) & (industry.wave >= 0)].copy()
            elif mode == "industry_strong":
                q = industry[industry.strong].copy()
            elif mode == "sector":
                q = industry.copy()
            elif mode == "profile":
                f = pd.read_parquet(OUT / "chosen_base_joint.parquet")
                z = stock.loc[f.index].join(f[["k", "gain", "strength"]])
                sel = (
                    events.stock0(z)
                    & (z.pct > 5.5)
                    & (z.pct <= 9.5)
                    & (z["tail"] <= 0.75)
                )
                q = ind.rank(z[sel], peer)
            else:
                q = universe(stock, peer, book, mode)
            if "k" in q:
                q["concept"] = q.k.map(names)
            q["algo"] = mode
            q["book"] = book
            details.append(q)
            for scenario in scenarios:
                selected = eligible(q, flag, scenario)
                for segment in (
                    ("full", "nonbull", "bull")
                    if mode not in ("online", "linked_online")
                    else ("full",)
                ):
                    subset = selected
                    if segment != "full":
                        subset = selected[selected.bull == (segment == "bull")]
                    path, nav = ind.replay(p, days, peer, subset)
                    key = dict(algo=mode, book=book, pool=scenario, market=segment)
                    sta = metrics.split(nav, path)
                    if len(path):
                        cols = [
                            n
                            for n in [
                                "day",
                                "code",
                                "k",
                                "basis",
                                "concept",
                                "audited",
                                "clear",
                                "financial",
                                "peer1",
                                "peer2",
                                "rho1",
                                "rho2",
                                "other_n",
                                "role",
                                "period",
                                "announced",
                                "repaired",
                                "repaired_pct",
                                "bz_item",
                                "ratio",
                                "sales_rank",
                                "comparables",
                                "uncertain",
                                "age",
                                "bull",
                                "pct",
                                "tail",
                                "sector",
                            ]
                            if n in subset
                        ]
                        path = path.merge(
                            subset[cols].rename(columns={"day": "signal"}),
                            on=["signal", "code"],
                            how="left",
                            validate="one_to_one",
                        )
                        require(
                            path.entry.fillna("").eq("").equals(path.net.isna()),
                            "存在未平仓，须单独报告",
                        )
                        require(
                            (
                                path.loc[path.net.notna(), "entry"]
                                < path.loc[path.net.notna(), "exit"]
                            ).all(),
                            "当日回转",
                        )
                        tickets.append(path.assign(**key))
                    if segment == "full" and scenario in (
                        "old",
                        "pool",
                        "all",
                        "announced",
                        "repaired",
                        "repaired_pct",
                    ):
                        accounts.append(nav.assign(**key))
                    if (
                        book == "base"
                        and segment == "full"
                        and mode in ("online", "strict", "profile")
                    ):
                        benchmark = dict(
                            online="online", strict="joint_fin", profile="joint"
                        )[mode]
                        target = None
                        if scenario == "old":
                            target = old.loc[benchmark]
                        if scenario in ("announced", "prior") and "scenario" in ref:
                            refset = ref[
                                (ref.scenario == scenario) & (ref["mode"] == benchmark)
                            ]
                            if len(refset) == 1:
                                target = refset.iloc[0]
                        if target is not None:
                            require(
                                abs(sta["equity"] - target.equity) < 1e-8
                                and sta["n"] == target.n,
                                "原对照不能复现 " + str(key),
                            )
                    records.append(
                        {
                            **key,
                            **sta,
                            "candidates": len(subset),
                            "signals": subset.day.nunique(),
                            "orders": len(path),
                            "override": int(
                                (path["clear"] & ~path.audited & path.net.notna()).sum()
                            )
                            if "audited" in path
                            else 0,
                        }
                    )
            print(book, mode, len(q), flush=True)
    dir = DIR if not opt.preview else ROOT / "preview"
    report = pd.DataFrame(records)
    table(dir / "summary.csv", report)
    table(dir / "accounts.parquet", metrics.joined(accounts))
    table(dir / "orders.parquet", metrics.joined(tickets))
    table(dir / "selections.parquet", metrics.joined(details))
    subset = report[
        (report.book == "base")
        & (report.market == "full")
        & (report.pool == scenarios[-1])
    ]
    print(
        subset[
            ["algo", "n", "override", "win", "equity", "dd", "late_equity"]
        ].to_string(index=False)
    )


if __name__ == "__main__":
    main()
