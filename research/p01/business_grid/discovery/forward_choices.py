"""延伸段重新计算股票、同群、指数和财报归属，检查交界前全部入场条件。"""

from unittest.mock import patch
import argparse
import json
import numpy as np
import pandas as pd
from online.p01 import roles_pick as rp, roles_market as rm, roles_risk
from engine import v7_peer
from . import (
    forward_panel as fp,
    forward_source as fs,
    recipes,
    factors,
    panel,
    lagged,
    vicinity as v,
    earnings,
    independent,
    strict,
    reference,
    manual,
)
from .common import init, table, digest, dump
from ..settings import require


def join(a, first, *, price=None, features=None):
    p = a.p
    path = a.dest / f"attribution_{first}.parquet"
    lagged.flow(p, a.waves, a.prices, a.dest, [(first, a.stop)])
    d = pd.read_parquet(path)
    peer = independent.Peer(p, a.waves)
    usable = p.available & p.bounded & np.isfinite(p.ret)
    groups = np.zeros((len(d), 5))
    for row in d[d.k >= 0].itertuples():
        t, j, w = row.t, row.j, row.wave
        require(peer.lock(t, j) == (w, row.role), "交界波段不一致")
        strong, weak, n, up, *_ = peer.status(t, j, w)
        idx = [
            i
            for i in a.waves[w].members
            if j != i
            and usable[t, i]
            and p.suitable[a.waves[w].confirmed : t + 1, i].all()
        ]
        require(n == len(idx) and n > 0, "同群范围变化")
        groups[row.Index] = (n, 100 * np.mean(p.ret[t, idx]), up / n, weak, strong)
    d[["ng", "group_ret", "group_up", "weak", "strong"]] = groups.astype(np.float32)
    d["agree"] = ((d.k >= 0) & (d.supports > 0)).astype("int8")
    index = d.t.to_numpy(int), d.j.to_numpy(int)
    with (
        patch.object(factors, "PRICE", price or a.dest / "bounds.npz"),
        patch.object(factors, "OUT", features or a.dest),
        np.errstate(invalid="ignore", divide="ignore"),
    ):
        tech = factors.technical(p)
        a.market = factors.market(p, tech)
        a.concept = factors.concepts(a.prices)
        stock = pd.DataFrame({key: tech[key][index] for key in panel.TECH}).replace(
            [np.inf, -np.inf], np.nan
        )
    del tech
    ratios = pd.read_parquet(earnings.DIR / "receipts.parquet", columns=["id", "ratio"])
    a.ratios = np.full(ratios.id.max() + 1, np.nan, np.float32)
    a.ratios[ratios.id] = ratios.ratio
    table(a.dest / "market.csv", a.market)
    # 与完整样本共用边界处理逻辑。输入仅来自本段。
    frame = pd.concat([d, stock], axis=1)
    with patch.object(strict, "SOURCE", lambda *unused: frame):
        return strict.centered(a, first)


def select(a, first, frame):
    x = panel.aligned(a, frame, "priority")
    extra, restrictions = v.additional(x, frame, False)
    ranks = recipes.ranks(x)
    locked = fs.verify()
    pool = pd.read_csv(strict.ROOT / "neighborhood/cascade/pool.csv")
    required = sorted(set(e for order in locked["order"].values() for e in order))
    tags = x.join(frame.wave)
    tags["quality"] = (x.verified + 2 * x.clear + 4 * x.strong + 8 * x.weak).astype(
        "uint8"
    )
    table(a.dest / "eligible.parquet", tags)
    picks = []
    log = []
    for k in v.AT:
        mode = {14: 0, 30: 0, 259: 2, 567: 3}[k]
        block = v.select(
            x.t.to_numpy(),
            x.j.to_numpy(),
            ranks[:, v.SCORE[k]],
            v.variations(x, k),
            extra,
            restrictions,
            mode,
            first,
            a.stop,
        )
        ref = np.load(v.path(False) / f"orders_{k}.npy", mmap_mode="r")
        overlap = a.cut - first + 1
        historical = ref[:729, -overlap:]
        require(
            np.array_equal(historical, block[:729, :overlap]),
            f"交界前 {k} 信号改变 {int((historical != block[:729, :overlap]).sum())}",
        )
        _, _, gates, _, _ = v.policies(a, k)
        for e in required:
            config = pool.iloc[e]
            if config.expert != k:
                continue
            rule = v.rule(int(config.chosen))
            gate = gates[rule.market, first - a.begin :]
            for i, stock in enumerate(block[rule.entry]):
                t = first + i
                picks.append(
                    dict(
                        t=t,
                        day=a.p.days[t],
                        expert=e,
                        template=k,
                        gate=bool(gate[i]),
                        j=int(stock) if gate[i] else -1,
                        first=int(stock),
                    )
                )
        log.append(
            dict(template=k, conditions=729, overlap=overlap, checked=729 * overlap)
        )
    table(a.dest / "seam_choices.csv", pd.DataFrame(log))
    table(a.dest / "selected.csv", pd.DataFrame(picks))
    print(
        "historical choices",
        sum(q["checked"] for q in log),
        "records",
        len(x),
        flush=True,
    )


def online(a, first, *, features=None):
    p = a.p
    view = rm.Market(p, replay=False, fetch_tail=False)
    cap = np.load((features or a.dest) / "daily_cap.npy", mmap_mode="r")
    # 补齐实盘在旧日历上可能省略的截面。情绪来自同期分别拉取的日线和涨停、炸板。
    for t in range(first, a.stop):
        day = p.days[t]
        row = a.market.iloc[t - a.begin]
        view.mv[day] = {
            code: float(cap[t, p.all_col[code]])
            for code in p.codes
            if code in p.all_col and np.isfinite(cap[t, p.all_col[code]])
        }
        view.scores[day] = row.score
        if day not in view.limits:
            src = fs.load(a.dest / "source", "limit_list_d", day)
            view.limits[day] = src.loc[src.limit.eq("U"), ["ts_code"]].to_dict(
                "records"
            )
    original = view.features

    def features(day):
        t = p.pos[day]
        require(day in view.limits, "缺少原始涨停存档 " + day)
        result = original(day)
        require(
            result["count"] == a.market.iloc[t - a.begin]["count"],
            "涨停家数不一致 " + day,
        )
        return result

    view.features = features

    def risk(day, codes):
        t = p.pos[day]
        return dict(
            available=True,
            as_of=day,
            window=30,
            min_ratio=0,
            cuts={p.codes[i]: ["研究剔除"] for i in np.flatnonzero(a.risk.all[t])},
        )

    peer = v7_peer.Book(p, a.waves)
    ac = manual.Account(a)
    reference.set_control(ac)
    logs = []
    with patch.object(roles_risk, "flags", risk):
        for t in range(first, a.stop):
            day = p.days[t]
            info, _, _ = rp.choose(view, peer, day, details=False)
            require(
                not info["tail30_missing"], "分时不足 " + str(info["tail30_missing"])
            )
            best = info["all_candidates"][:1]
            j = p.col[best[0]["code"]] if best else -1
            w = ac.peer.lock(t, j)[0] if j >= 0 else -1
            if t <= a.cut:
                require(
                    j == ac.series[0, t - a.begin],
                    f"线上交界不同 {day} {j} {ac.series[0, t - a.begin]}",
                )
            logs.append(
                dict(
                    t=t,
                    day=day,
                    j=j,
                    wave=w,
                    pool=info["risk"]["cut"],
                    size=info["n_candidates"],
                    score=info["sent_score"],
                    count=info["limit_up_count"],
                    stamp=info["concept_member_observed"],
                    industry=json.dumps(
                        info["industry_membership"], ensure_ascii=False, default=str
                    ),
                )
            )
    table(a.dest / "online.csv", pd.DataFrame(logs))
    print("control", len(logs), "buys", sum(q["j"] >= 0 for q in logs), flush=True)


def run(a, first):
    frame = join(a, first)
    select(a, first, frame)
    online(a, first)
    dump(
        a.dest / "signal_check.json",
        dict(
            start=a.p.days[first],
            stop=a.p.days[-1],
            count=a.cut - first + 1,
            lock=fs.HASH,
            files={
                k: digest(a.dest / k)
                for k in (
                    "online.csv",
                    "market.csv",
                    "selected.csv",
                    "eligible.parquet",
                )
            },
        ),
    )


def main():
    c = argparse.ArgumentParser()
    c.add_argument("--last", default="20261215")
    c.add_argument("--span", type=int, default=30)
    args = c.parse_args()
    init()
    a = fp.build(args.last)
    run(a, a.cut - args.span + 1)


if __name__ == "__main__":
    main()
