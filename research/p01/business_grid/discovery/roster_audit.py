"""把每次排序、当日观察条件、候选与领衔账户逐笔证据连起来。"""

import argparse
import json

import numpy as np
import pandas as pd
from . import (
    basket,
    enriched,
    pilots,
    rank_slots as slots,
    roster,
)
from .common import init, table, dump, digest
from ..settings import require


def outpath(key):
    return roster.directory() / "evidence" / key


def schedule(b, src, order, flags):
    check = json.loads((src / "audit.json").read_bytes())
    src0 = src / "calendar.npz"
    require(digest(src0) == check["files"][src0.name], "持仓历史有变")
    with np.load(src0) as vals:
        n, w = vals["count"], vals["wins"]
        single = vals["routes"][0]
    years = b.dates
    classes = basket.contexts(b)
    tasks = []
    for k in np.unique(order[order >= 0]):
        h, o = b.recheck(np.full(b.size[1], k, np.int16), miss=True)
        if len(o):
            closed = o[o.exit.ne("")]
            require(np.array_equal(h.sells.cumsum(), n[k]), "模拟卖出人数错误")
            rec = (
                closed.groupby("exit")
                .net.apply(lambda x: int((x > 0).sum()))
                .reindex(years, fill_value=0)
            )
            require(np.array_equal(rec.cumsum(), w[k]), "模拟盈利记录错误")
            tasks.append(o.assign(origin=k))
    history = pd.concat(tasks, ignore_index=True)
    logs = []
    codes = np.asarray(b.a.p.codes)
    names = np.asarray(b.tags.names)
    first = b.stamp("20230101") - 1
    dates = np.array(roster.changes(years, "每年"))
    by = {}
    for k, events in history.groupby("origin"):
        closed = events[events.exit.ne("")].copy()
        by[k] = (np.array(closed.exit), np.array(closed.net))
    for t in range(first, b.size[1]):
        top = order[:, t]
        active = -1
        cutoff = dates[dates.searchsorted(t, side="right") - 1]
        for rank, k in enumerate(top[:3], 1):
            if k < 0:
                continue
            sold, net = by[k]
            end = sold.searchsorted(years[t], side="left")
            n0 = min(end, 8)
            won = int((net[end - n0 : end] > 0).sum())
            enabled = end < 8 or won >= 5
            require(enabled == flags[k, t], "独立回放的八笔状态不一致")
            j = b.picks[k, t]
            topic = classes[k, t]
            if active < 0 and enabled and j >= 0:
                active = k
            logs.append(
                dict(
                    signal=years[t],
                    decision=years[cutoff],
                    ordinal=rank,
                    expert=k,
                    observed=years[t - 1],
                    history=end,
                    recent=n0,
                    wins=won,
                    enabled=enabled,
                    oldest=sold[end - n0] if n0 else "",
                    last=sold[end - 1] if end else "",
                    j=j,
                    code=codes[j] if j >= 0 else "",
                    concept=names[topic] if topic >= 0 else "",
                    eligible=active == k and j >= 0,
                )
            )
        require(active == single[t], "观察状态与主方案首选不一致")
    return pd.DataFrame(logs), history


def main_case(b, key):
    out = outpath(key)
    src = slots.source(key)
    multi = slots.root(key)
    order, enabled, profiles = slots.load(src)
    traffic, observe = schedule(b, src, order[0], enabled[0])
    table(out / "signal_log.csv", traffic)
    table(out / "observations.parquet", observe)
    table(out / "templates.csv", pilots.attributes(b))
    scores = []
    tickets = []
    curves = []
    for folder, c, ids in [(src, "config", (0, 1)), (multi, "id", (0, 25, 14, 39))]:
        meta = json.loads((folder / "audit.json").read_bytes())

        def data(filename):
            require(
                digest(folder / filename) == meta["files"][filename], "执行明细变化"
            )
            frame = (
                pd.read_csv(folder / filename)
                if filename.endswith(".csv")
                else pd.read_parquet(folder / filename)
            )
            if c == "config":
                frame = frame[frame.method == "定期重选"]
            active = frame[frame[c].isin(ids)].copy()
            label = "r" if c == "config" else "m"
            return active.assign(algo=label + active[c].astype(str))

        q = data("scores.csv" if c == "config" else "scores.parquet")
        o = data("orders.parquet")
        h = data("daily.parquet")
        if c == "config":
            o = o.assign(slot=0)
        for s in q.itertuples():
            tx = o[(o.algo == s.algo) & (o.begin == s.begin)]
            daily = h[(h.algo == s.algo) & (h.begin == s.begin)]
            ready = tx[tx.entry.ne("")]
            done = ready[ready.exit.ne("")]
            require(len(done) == s.n and (done.net > 0).sum() == s.w, "成交数不符")
            require(
                len(daily) > 0 and np.isclose(daily.nav.iloc[-1], s.equity),
                "期末净值不符",
            )
            values = np.r_[1.0, daily.nav]
            require(
                np.isclose((1 - values / np.maximum.accumulate(values)).max(), s.dd),
                "回撤不符",
            )
            require(
                np.array_equal(
                    ready.entry.to_numpy(), np.asarray(b.a.p.days)[ready.t + 1]
                ),
                "隔夜成交日错误",
            )
            require(
                (done.exit > done.exit_signal).all()
                and (done.exit_signal >= done.entry).all(),
                "T+1 时序不符",
            )
            require(
                not b.a.risk.all[tx.t, tx.j].any()
                and not b.a.risk.morning[ready.t + 1, ready.j].any(),
                "新增风险漏网",
            )
            require(
                b.a.p.available[tx.t, tx.j].all()
                and b.a.p.valid[ready.t + 1, ready.j].all(),
                "不合格股票",
            )
            require(b.a.p.seasoned[ready.t + 1, ready.j].all(), "上市日数不足")
            if s.algo == "r0":
                qc = traffic[(traffic.signal >= daily.day.iloc[0]) & traffic.eligible]
                joined = tx.merge(
                    qc,
                    on=["signal", "expert", "code", "concept", "j"],
                    validate="one_to_one",
                )
                require(len(joined) == len(tx), "单仓提案脱离观察条件")
        tickets.append(o)
        curves.append(h)
        scores.append(q[["algo", "begin", "n", "w", "win", "equity", "dd", "combined"]])
    table(out / "comparison.csv", pd.concat(scores, ignore_index=True))
    table(out / "daily.parquet", pd.concat(curves, ignore_index=True))
    sales = pd.concat(tickets, ignore_index=True)
    table(out / "orders.parquet", sales)
    proof = pilots.check_proofs(b.a, sales, out)
    audit = dict(
        entrances=len(sales),
        unique=len(proof),
        checked=int(proof.verified.sum()),
        overrides=int((~proof.verified).sum()),
        files={
            k: digest(out / k)
            for k in (
                "ledger.csv",
                "proof.parquet",
                "daily.parquet",
                "orders.parquet",
                "comparison.csv",
                "templates.csv",
                "signal_log.csv",
                "observations.parquet",
            )
        },
    )
    dump(out / "audit.json", audit)
    print(key, len(proof), int(proof.verified.sum()), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("keys", nargs="+")
    opts = cli.parse_args()
    init()
    for key in opts.keys:
        require(
            key in ("base", "expanded")
            or key
            in [
                f"{p}/{j}"
                for p in ("partial", "verified")
                for j in range(1, len(enriched.CASES))
            ],
            "未知策略目录",
        )
        with slots.assets(key) as b:
            main_case(b, key)
        del b


if __name__ == "__main__":
    main()
