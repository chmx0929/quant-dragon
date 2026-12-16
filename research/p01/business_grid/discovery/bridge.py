"""固定线上选股和买卖规则，对比牛市概念快照缺失、补充映射和直接替换。"""

import argparse
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
import pandas as pd
from .. import events, themes
from ..settings import OUT, require
from . import (
    panel,
    independent,
    fixed,
    manual,
    reference,
    gross,
    gross_matched,
    crossover,
    matched,
    lagged,
)
from .common import ROOT, init, table, dump, digest

DIR = gross.DIR / "bridge"
MODES = ("priority", "agree", "clear", "backed")
SCOPE = ("all", "repaired", "conservative", "old")


def aligned(a):
    p = a.p
    names = pd.read_csv(OUT / "concepts.csv").sort_values("k")
    close, vol = themes.load_market(p, list(zip(names.code, names.name, strict=True)))
    require(
        np.array_equal(close, np.load(OUT / "concept_close.npy"), equal_nan=True),
        "业务指数行情已变化",
    )
    # 使用可追溯的概念官方成交量，避免退回到今天的成员表对过去做全量金额加总。
    features = themes.trends(close, vol, vol)
    universe = pd.read_parquet(OUT / "universe.parquet")
    base = universe[["t", "j"]].copy()
    base["rid"] = base.index
    require(not base.duplicated(["t", "j"]).any(), "存在重复股日")
    rows = []
    log = pd.read_csv(lagged.DIR / "chunks.csv")
    for rec in log.itertuples():
        src = lagged.DIR / f"attribution_{rec.first}.parquet"
        require(digest(src) == rec.sha256, "概念归属哈希变化")
        q = pd.read_parquet(src)
        ids = base[base.t.between(rec.first, rec.last)]
        z = ids.merge(q, on=["t", "j"], how="inner", validate="one_to_one")
        rows.append(z)
    linked = pd.concat(rows, ignore_index=True).sort_values("rid")
    linked["agree"] = ((linked.k >= 0) & (linked.supports > 0)).astype(int)
    linked = linked[linked.k >= 0].copy()
    t = linked.t.to_numpy(int)
    j = linked.j.to_numpy(int)
    k = linked.k.to_numpy(int)
    linked["strength"] = features["strength"][t, k]
    linked["gain"] = p.adj[t, j] / p.adj[features["low"][t, k], j] - 1
    linked["rising"] = features["bull"][t, k].astype(int)
    linked["regular"] = features["regular"][t, k]
    linked["flow"] = features["official_vol"][t, k]
    linked["in_market"] = universe.loc[linked.rid, "bull"].to_numpy(bool)
    linked["audited"] = linked.ranked.astype(bool)
    linked["clear"] = linked.clear.astype(bool)
    linked["concept"] = names.name.to_numpy()[k]
    linked = linked.set_index("rid")
    ok = (
        (~linked.in_market | linked.rising.eq(1))
        & linked.regular
        & linked.flow
        & linked.gain.ge(0)
        & np.isfinite(linked.strength)
    )
    require((linked.audited | linked.clear).all(), "业务或强联动缺失")
    out = {}
    for mode in MODES:
        mask = panel.basic(linked, mode)
        exact = linked[mask & ok].drop(columns=["t", "j"])
        out["recent_" + mode] = exact
        dest = DIR / ("recent_" + mode + ".parquet")
        table(dest, exact, index=True)
        require(
            pd.read_parquet(dest, columns=["wave"]).index.equals(exact.index),
            "写出遗漏股日索引",
        )
    return universe, linked, out


def rankings(assets):
    p = assets.p
    universe, links, groups = aligned(assets)
    stock = (
        events.stock0(universe)
        & (universe.pct > 5.5)
        & (universe.pct <= 9.5)
        & universe["tail"].le(0.75)
    )
    ctrl = pd.read_parquet(ROOT / "fixed/selections.parquet")
    ctrl = ctrl.loc[ctrl.book.eq("base")].copy()
    cols = (
        "t j day code k wave role strong weak bull rank clear audited algo book".split()
    )
    ctrl = ctrl[cols]
    ctrl["k"] = ctrl.k.fillna(-1).astype(int)
    for key in ["clear", "audited"]:
        ctrl[key] = ctrl[key].eq(True)
    industry = ctrl[ctrl.algo.eq("sector")].copy()
    base = ctrl[ctrl.algo.eq("online")].copy()
    require(
        industry[~industry.bull].code.tolist() == base.code.tolist(),
        "既有非牛市选股路径不一致",
    )
    peer = independent.Peer(p, assets.waves)
    bridge = []
    for mode in MODES:
        name = "recent_" + mode
        data = groups[name]
        x = universe.loc[universe.index.intersection(data.index)]
        z = x[stock.loc[x.index]].join(data)
        before = z.pop("wave").to_dict()
        z.pop("role")
        for r in z.itertuples():
            require(peer.lock(r.t, r.j)[0] == before[r.Index], "同群锁定不一致")
        ranked = independent.rank(z, peer)
        ranked["book"] = "base"
        ranked["algo"] = name
        bridge.append(ranked)
        bridge.append(ranked[~ranked.bull].assign(algo="off_" + mode))
        if mode == "priority":
            bridge.append(
                pd.concat([base, ranked.loc[ranked.bull, cols]], ignore_index=True)
                .sort_values(["t", "rank"])
                .assign(algo="splice")
            )
        # 行业及排序保持 P01 原定义，只恢复多头日的概念确认层，另外对所有日期强制同群。
        confirmed = links[panel.basic(links, mode) & links.rising.eq(1)]
        ids = pd.MultiIndex.from_frame(confirmed[["t", "j"]])
        allow = pd.MultiIndex.from_frame(industry[["t", "j"]]).isin(ids)
        bridge.append(industry[~industry.bull | allow].assign(algo="refill_" + mode))
        eligible = links[panel.basic(links, mode)]
        ids = pd.MultiIndex.from_frame(eligible[["t", "j"]])
        valid = pd.MultiIndex.from_frame(industry[["t", "j"]]).isin(ids)
        bridge.append(
            industry[(~industry.bull | allow) & valid].assign(algo="industry_" + mode)
        )
    q = pd.concat([d.reindex(columns=cols) for d in bridge], ignore_index=True)
    require(not q.duplicated(["t", "algo", "j"]).any(), "拟单重复")
    table(DIR / "selected.parquet", q)
    return q


def replay():
    a = panel.assets()
    account = manual.Account(a)
    days = independent.input_series(a.p)
    peer = independent.Peer(a.p, a.waves)
    q = rankings(a)
    rows = []
    history = []
    tickets = []
    for name in SCOPE:
        for mode, frame in q.groupby("algo", sort=False):
            x = fixed.eligible(frame, a.risk, name)
            rule = reference.set_control(account, name, mode, q)
            h, o = gross.exact(account, rule)
            with patch.object(independent, "COST", 0.0):
                trades, path = independent.replay(a.p, days, peer, x)
            err = float(np.max(np.abs(h.nav.to_numpy() - path.nav.to_numpy())))
            require(
                err < 1.0e-8 and o.net.count() == trades.net.count(), "账户复核失败"
            )
            key = dict(pool=name, book="base", algo=mode, market="full")
            history.append(h.assign(**key))
            tickets.append(o.assign(**key))
            rows.append(
                dict(
                    **key,
                    **gross.split(h, o),
                    signals=x.t.nunique(),
                    bull=x[x.bull].t.nunique(),
                    max_error=err,
                )
            )
    z = pd.DataFrame(rows)
    table(DIR / "summary.csv", z)
    table(DIR / "daily.parquet", pd.concat(history, ignore_index=True))
    table(DIR / "orders.parquet", pd.concat(tickets, ignore_index=True))
    table(
        DIR / "fixed/summary.csv",
        pd.concat(
            [
                z,
                pd.read_csv(
                    gross.DIR / "fixed/summary.csv", float_precision="round_trip"
                ),
            ],
            ignore_index=True,
        ),
    )
    dump(
        DIR / "checks.json",
        dict(
            models=len(z),
            max_error=z.max_error.max(),
            selected=digest(DIR / "selected.parquet"),
        ),
    )
    print(
        z[z["pool"].eq("all")][
            [
                "algo",
                "signals",
                "bull",
                "n",
                "win",
                "equity",
                "dd",
                "late_win",
                "late_equity",
                "late_dd",
            ]
        ]
        .round(4)
        .to_string(index=False)
    )


def cross(opt):
    old = crossover.choice
    from . import earnings, link_check
    from .. import receipts
    from functools import lru_cache

    @lru_cache(maxsize=1)
    def ledger():
        return pd.read_parquet(earnings.DIR / "receipts.parquet")

    enriched = {}

    def fill(a, q):
        codes = np.asarray(a.p.codes + [""])
        q["peer1"] = codes[q.witness1.to_numpy(int)]
        q["peer2"] = codes[q.witness2.to_numpy(int)]
        q["other"] = q.peer1
        q["other_n"] = q.same
        q["financial"] = q.audited
        q["basis"] = np.select(
            [q["proof"] % 4 == 3, q["proof"] % 4 == 2],
            ["主营分项", "规模"],
            default="强联动",
        )
        days = a.df.loc[q.index, "day"]
        q["period"] = days.map(receipts.window)
        q["announced"] = ""
        q["bz_item"] = ""
        q["sales_rank"] = 0
        q["comparables"] = 0
        data = ledger()
        for period, g in q[q["proof"] >= 4].groupby("period"):
            f = data[data.period.eq(period) & data.valid]
            keys = days.loc[g.index].map(lambda v: int(f.announced.lt(v).sum()))
            for ids in keys.groupby(keys).groups.values():
                current, _ = link_check.current_ledger(f, days.loc[ids[0]], a.p.col)
                available = current.reset_index().set_index("id")
                fields = ["announced", "bz_item", "sales_rank", "comparables"]
                subset = available.loc[
                    q.loc[ids, "proof"].to_numpy() // 4,
                    ["announced", "bz_item", "rank", "peers"],
                ]
                for key, col in zip(fields, subset.columns, strict=True):
                    q.loc[ids, key] = subset[col].to_numpy()
        return q

    def alt(a, mode):
        if mode.startswith("recent_"):
            q = pd.read_parquet(DIR / (mode + ".parquet"))
            require(np.array_equal(q.wave, a.obs.rel[q.index, 0]), "同群主键不符")
            if opt.task in ("control", "compare"):
                if mode not in enriched:
                    enriched[mode] = fill(a, q)
                return enriched[mode]
            return q
        return old(a, mode)

    data = SimpleNamespace(
        task=opt.task,
        pool=opt.pool,
        book="base",
        modes=[
            m.removeprefix("static_")
            if m == "online" or m.startswith("static_")
            else "recent_" + m
            for m in opt.modes
        ],
        limit=opt.limit,
    )
    with (
        gross_matched.free(),
        patch.object(matched, "ROOT", DIR),
        patch.object(matched, "DIR", DIR / "matched"),
        patch.object(crossover, "ROOT", DIR),
        patch.object(crossover, "choice", alt),
    ):
        matched.run(data)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=["replay", "cpu", "control", "gpu", "compare"])
    cli.add_argument("--pool", default="all")
    cli.add_argument("--limit", type=int, default=0)
    cli.add_argument("--modes", nargs="+", choices=MODES, default=MODES)
    opt = cli.parse_args()
    init()
    if opt.task == "replay":
        replay()
    else:
        cross(opt)


if __name__ == "__main__":
    main()
