"""已复核的条件切换方案接续，只使用冻结的两份排名和各日收盘时的可用信息。"""

from datetime import datetime
from pathlib import Path
from unittest.mock import patch
import argparse
import json

import numpy as np
import pandas as pd

from . import (
    allocations,
    basket,
    continuation as cb,
    forward_choices as fc,
    forward_replay as fr,
    forward_source as fs,
    labels,
    period_bank as pb,
    prior_grid as pg,
    rank_slots as slots,
    regime as rg,
    regime_review as rr,
    rolling,
    roster,
)
from .common import digest, dump, init, table
from ..settings import require

DIR = rg.DIR / "extension"
LOCK = DIR / "locked.json"


def freeze():
    cb.freeze()
    base = Path(__file__).parent
    files = {
        n: digest(base / n)
        for n in (
            "continuation.py",
            "regime.py",
            "regime_review.py",
            "regime_extension.py",
            "rank_slots.py",
            "bank.py",
            "basket.py",
            "allocations.py",
            "forward_choices.py",
            "REGIME_EXTENSION.md",
        )
    }
    files["parent"] = digest(cb.LOCK)
    for x in ("rankings.csv", "daily.parquet", "orders.parquet", "comparison.csv"):
        files[x] = digest(rr.DIR / x)
    for x in ("schedule.npz", "layout.csv", "scores.parquet"):
        files[x] = digest(rg.DIR / "recent" / x)
    layout, _, _, _, _ = rr.params()
    rankings = pd.read_csv(rr.DIR / "rankings.csv")
    z = rankings.loc[(rankings.signal == 20261130) & (rankings["rank"] <= 2)]
    plans = {}
    for key, name in zip(rr.KEYS, rr.NAMES, strict=True):
        q = layout.loc[key]
        require(int(q.id) == key, "方案编号错误")
        info = dict(
            state=q.state,
            first=float(q["first"]),
            gate=int(q.gate),
            group=int(q.group),
            rule=key,
        )
        for sign, field in [(True, "up"), (False, "down")]:
            seq = z.loc[(z.algo == name) & z.positive.eq(sign)].sort_values("rank")
            require(len(seq) == 2 and seq.through.eq(20261130).all(), "月末名单不完整")
            info[field] = seq.expert.astype(int).tolist()
        plans[name] = info
    frozen = dict(asof=fs.LAST, plans=plans, files=files)
    if LOCK.exists():
        old = json.loads(LOCK.read_bytes())
        old.pop("timestamp")
        require(old == frozen, "封存依赖改变")
    else:
        dump(LOCK, dict(timestamp=datetime.now(cb.TZ).isoformat(), **frozen))
    print(digest(LOCK), plans, flush=True)
    return frozen


def flags(b):
    ordinary = cb.observed(b)
    raw = allocations.series(b)
    pre = pb.observations(True, 2)
    offset = pre[0].shape[1]
    full = [np.column_stack([pre[i], raw[i] + pre[i][:, -1:]]) for i in (1, 2)]
    other = roster.observer(*full, *roster.GATES[0])[:, offset:]
    return {4: ordinary, 0: np.ascontiguousarray(other)}


def extend_schedule(old, state, up, down, seam):
    require(seam + 1 == old.shape[1] and len(state) >= seam + 1, "日期不连续")
    pair = np.where(
        np.asarray(state)[None, :], np.asarray(up)[:, None], np.asarray(down)[:, None]
    )
    require(np.array_equal(old[:, seam], pair[:, seam]), "交界排名错位")
    pair[:, :seam] = old[:, :seam]
    return pair.astype(old.dtype)


def replay(b, config, states, allowed):
    n = b.size[1]
    seam = b.stamp(fs.LAST)
    _, old, original, days, _ = rr.params()
    require(np.array_equal(b.dates[: seam + 1], days), "接续日期漂移")
    topics = basket.contexts(b)
    design = slots.designs().iloc[0]
    decisions = []
    summary = []
    curves = []
    trades = []
    for name, item in config["plans"].items():
        flag = allowed[item["gate"]]
        require(
            np.array_equal(flag[:, : seam + 1], original[item["gate"]]), "胜率开关漂移"
        )
        state = states[item["state"]].to_numpy(bool)
        order = extend_schedule(
            old[item["group"]], state, item["up"], item["down"], seam
        )
        # 交界前的当月也须逐日精确符合封存的两套名单。
        for d in range(b.stamp("20261130"), n):
            require(
                np.array_equal(order[:, d], item["up" if state[d] else "down"]),
                "旧月末名单不符合历史",
            )
            if d < seam:
                continue
            for k, j in enumerate(order[:, d]):
                decisions.append(
                    dict(
                        algo=name,
                        day=b.dates[d],
                        slot=k,
                        state=item["state"],
                        positive=state[d],
                        expert=j,
                        enabled=flag[j, d],
                        as_of=b.dates[d - 1],
                        pick=b.picks[j, d],
                    )
                )
        for year in (2022, 2023, 2024, 2025, 2026, 0):
            start = max(0, b.stamp(str(year) + "0101") - 1) if year else seam
            daily, orders = slots.verify(b, order, flag, topics, design, start, n)
            daily["nav"] = daily.slot_0 * item["first"] + daily.slot_1 * (
                1 - item["first"]
            )
            if year:
                with patch.object(cb.cr, "DIR", rr.DIR):
                    cb.verify_prefix(daily, orders, name, year)
            used = daily[daily.day >= fs.LAST].copy()
            for col in ("n", "w"):
                used[col] -= used[col].iloc[0]
            used["total"] = used.nav
            used["nav"] = used.nav / used.nav.iloc[0]
            key = dict(algo=name, begin=year)
            curves.append(used.assign(**key))
            v = rolling.stats(
                used.nav.to_numpy(), used.n.to_numpy(), used.w.to_numpy(), 0, len(used)
            )
            summary.append(
                dict(
                    **key,
                    n=int(v[0]),
                    w=int(v[1]),
                    win=v[1] / v[0] if v[0] else np.nan,
                    equity=v[2],
                    dd=v[3],
                    sessions=n - seam - 1,
                    full=used.total.iloc[-1],
                )
            )
            if orders.empty:
                require(v[0] == 0, "没有订单却有平仓")
                continue
            z = orders[
                (orders.signal >= fs.LAST)
                | (orders.entry.ne("") & (orders.exit.eq("") | (orders.exit > fs.LAST)))
            ].copy()
            require(
                int((z.exit > fs.LAST).sum()) == v[0]
                and int(z.net.gt(0).sum()) == v[1],
                "接续平仓统计不符",
            )
            if not len(z):
                continue
            for x in z[z.entry.ne("")].itertuples():
                p = b.a.p
                d = x.t + 1
                require(
                    p.days[d] == x.entry
                    and not b.a.risk.all[x.t, x.j]
                    and not b.a.risk.morning[d, x.j]
                    and p.valid[d, x.j]
                    and not p.halted[d, x.j]
                    and p.open[d, x.j] < p.ceiling[d, x.j],
                    "不允许入场",
                )
                if x.exit:
                    stop = p.pos[x.exit]
                    require(
                        d < stop
                        and x.entry <= x.exit_signal < x.exit
                        and p.open[stop, x.j] > p.floor[stop, x.j]
                        and np.isclose(
                            x.net,
                            p.aopen[stop, x.j] / p.aopen[d, x.j] - 1,
                            atol=1e-11,
                            rtol=1e-11,
                        ),
                        "不允许出场或收益不符",
                    )
            trades.append(z.assign(**key))
    results = pd.DataFrame(summary)
    actual = pd.concat(trades, ignore_index=True)
    dest = b.a.dest
    table(dest / "comparison.csv", results)
    table(dest / "daily.parquet", pd.concat(curves, ignore_index=True))
    table(dest / "orders.parquet", actual)
    table(dest / "decisions.csv", pd.DataFrame(decisions))
    fr.record(b.a, actual)
    print(
        results[results.begin.isin([0, 2022])].round(5).to_string(index=False),
        flush=True,
    )


def run(last):
    config = freeze()
    with patch.object(cb, "DIR", DIR):
        a, cfg, by, source = cb.build(last)
    start = a.cut - 29
    with pb.assets(False) as b:
        cb.risks(a, b, by, cfg)
        frame = fc.join(a, start)
        with (
            patch.object(labels, "END", last),
            patch.object(labels, "quotes", pg.padded),
        ):
            plus = cb.compose(a, b, start, frame)
            checked = rr.independent_market(plus)
            table(a.dest / "states.csv", checked[checked.day >= fs.LAST])
            states = rg.exact_states(a.p, plus.dates, plus.states)
            replay(plus, config, states, flags(plus))
    outputs = (
        "comparison.csv",
        "states.csv",
        "daily.parquet",
        "orders.parquet",
        "decisions.csv",
        "selected.csv",
        "ledger.csv",
        "effective_risks.csv",
        "proof.parquet",
        "seam_risk.csv",
    )
    dump(
        a.dest / "audit.json",
        dict(
            locked=digest(LOCK),
            through=last,
            days=cfg["days"][1:],
            prefix=(a.cut + 1 - a.begin) * 576,
            checked=(a.cut - start + 1) * 576,
            source=digest(source / "source/complete.json"),
            files={k: digest(a.dest / k) for k in outputs},
        ),
    )


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("--last", choices=("20261215", "20261216"))
    opt = p.parse_args()
    if opt.last:
        run(opt.last)
    else:
        freeze()


if __name__ == "__main__":
    main()
