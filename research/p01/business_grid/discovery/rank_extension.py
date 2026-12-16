"""封存单仓与弱时期切换，计算未参与调参的接续日。"""

import argparse
from datetime import datetime
import json
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd

from . import (
    balance_clock as bc,
    balance_focus as bf,
    basket,
    continuation as cb,
    forward_choices as fc,
    forward_replay as fr,
    forward_source as fs,
    labels,
    nested,
    period_bank as pb,
    prior_grid as pg,
    rank_exposure as exp,
    rank_focus as rf,
    rank_slots as slots,
    rank_train as tr,
    regime_extension as re,
    rolling,
)
from .common import init, table, digest, dump
from ..settings import require, OUT

DIR = rf.DIR.parent / "extension"
LOCK = DIR / "locked.json"
TARGET = "20261130"


def families():
    return [(rf.DIR, bc.STRONG), (bf.DIR, tuple("b_" + k for k in bc.WEAK))]


def freeze():
    re.freeze()
    hashes = {}
    scripts = Path(__file__).parent
    for s in (
        "rank_focus.py",
        "rank_train.py",
        "rank_exposure.py",
        "rank_proof.py",
        "rank_records.py",
        "rank_switch.py",
        "rank_extension.py",
        "RANK_EXTENSION.md",
        "balance.py",
        "balance_clock.py",
        "balance_focus.py",
        "single_rank.py",
        "committee.py",
        "smooth_review.py",
        "forward_replay.py",
    ):
        hashes[s] = digest(scripts / s)
    for folder, keys in [
        *(
            (k, ["signals.parquet", "orders.parquet", "daily.parquet", "calendar.csv"])
            for k, _ in families()
        ),
        (bc.DIR, ["rankings.csv", "signals.parquet", "history.parquet", "states.csv"]),
    ]:
        for k in keys:
            file = nested.read(folder, k)
            hashes[file.relative_to(OUT).as_posix()] = digest(file)
    votes = pd.read_csv(rf.DIR / "calendar.csv")
    last = votes.iloc[-1]
    require(
        last["update"] == int(TARGET)
        and last.through == int(TARGET)
        and last.second
        and last.positive > 0.25,
        "月末名次或比例不同",
    )
    ranks = pd.read_csv(bc.DIR / "rankings.csv")
    q = bc.ch.metadata().set_index("plan")
    plans = {}
    for folder, keys in families():
        signals = pd.read_parquet(
            folder / "signals.parquet", filters=[("signal", ">=", TARGET)]
        )
        for key in keys:
            info = signals[signals.algo.eq(key)]
            name = info.plan.iat[0]
            require(
                info.plan.eq(name).all()
                and info.position.eq(2).all()
                and info.quota.eq(1).all()
                and info.signal.iat[-1] == fs.LAST
                and info.signal.iat[0] == TARGET,
                "非期末配置",
            )
            program = bc.policy(q, name)
            require(name in bc.STRONG and program["gate"] == 4, "观察控制不一致")
            choices = {}
            for side, col in ((True, "up"), (False, "down")):
                section = ranks[
                    (ranks.plan == name)
                    & (ranks.signal == int(TARGET))
                    & (ranks["rank"] == 2)
                    & (ranks.positive == side)
                ]
                require(
                    len(section) == 1 and section.through.iat[0] == int(TARGET),
                    "缺少第二名",
                )
                choices[col] = int(section.expert.iat[0])
            plans[key] = dict(
                plan=name,
                condition=program["state"],
                delay=int(program["choice"] == "延迟一日"),
                **choices,
            )
    frozen = dict(
        asof=fs.LAST,
        update=TARGET,
        rank=2,
        quota=1.0,
        share=float(last.share),
        positive=float(last.positive),
        parent=digest(re.LOCK),
        files=hashes,
        plans=plans,
    )
    if LOCK.exists():
        previous = json.loads(LOCK.read_bytes())
        previous.pop("timestamp")
        require(previous == frozen, "封存内容改变，不可替换历史")
    else:
        dump(LOCK, dict(timestamp=datetime.now(cb.TZ).isoformat(), **frozen))
    print("rank", digest(LOCK), len(plans), flush=True)
    return frozen


def extend(b, states, agenda, config, folder, name):
    p = config["plans"][name]
    data = pd.read_parquet(
        nested.read(folder, "signals.parquet"), filters=[("algo", "=", name)]
    )
    seam = b.stamp(fs.LAST)
    count = b.size[1]
    day = b.dates
    require(np.array_equal(data.signal, day[: seam + 1]), "衔接日错位")
    plan = np.full(count, -1, np.int16)
    quota = np.ones(count, bool)
    plan[: seam + 1] = data.method.to_numpy()
    quota[: seam + 1] = data.quota.eq(1)
    events = []
    for i in range(b.stamp(TARGET), count):
        state = p["condition"]
        t = i - p["delay"]
        sign = True if state == "全段" else bool(states[state].iat[t])
        expert = p["up" if sign else "down"]
        live = bool(agenda[expert, i])
        chosen = expert if live else -1
        if i <= seam:
            require(
                plan[i] == chosen and expert == data.expert.iat[i], "边界前订单改变"
            )
        plan[i] = chosen
        events.append(
            dict(
                day=day[i],
                algo=name,
                rule=p["plan"],
                positive=sign,
                state=state,
                known=day[t],
                eligibility=day[i - 1],
                expert=expert,
                enabled=live,
                method=chosen,
            )
        )
    return plan, quota, events


def verify_deals(b, out):
    if out.empty:
        return
    p = b.a.p
    for x in out[out.entry.ne("")].itertuples():
        j = x.j
        e = x.t + 1
        require(
            p.days[e] == x.entry
            and not b.a.risk.all[x.t, j]
            and not b.a.risk.morning[e, j]
            and p.valid[e, j]
            and not p.halted[e, j]
            and 0 < p.open[e, j] < p.ceiling[e, j],
            "接续买入不可执行",
        )
        if x.exit:
            d = p.pos[x.exit]
            require(
                e < d
                and x.entry <= x.exit_signal < x.exit
                and not p.halted[d, j]
                and p.open[d, j] > p.floor[d, j]
                and np.isclose(
                    x.net, p.aopen[d, j] / p.aopen[e, j] - 1, rtol=1.0e-11, atol=1.0e-11
                ),
                "接续退出时点或盈亏错误",
            )


def replay(b, states, config):
    seam = b.stamp(fs.LAST)
    n = b.size[1]
    active = cb.observed(b)
    topics = basket.contexts(b)
    design = pd.Series(dict(width=1, seats=1, kind=2, themes=False))
    allow = np.ones_like(b.picks, bool)
    all_daily = []
    all_trades = []
    choices = []
    scores = []
    for folder, keys in families():
        for name in keys:
            route, quota, story = extend(b, states, active, config, folder, name)
            choices.extend(story)
            for year in (2022, 2023, 2024, 2025, 2026, 0):
                start = max(0, b.stamp(str(year) + "0101") - 1) if year else seam
                raw = tr.simulate(
                    route[None],
                    quota[None],
                    b.picks,
                    b.sold,
                    b.opening,
                    b.mark,
                    start,
                    n,
                )
                daily, orders = slots.verify(
                    b, route[None], allow, topics, design, start, n
                )
                if not orders.empty:
                    frame = exp.independent(
                        daily, orders, np.where(quota[start:], 1.0, 0.5)
                    )
                    daily["nav"] = frame.nav
                require(
                    all(
                        np.allclose(daily[k], a[0], rtol=1e-10, atol=1e-10)
                        for a, k in zip(raw, ("nav", "n", "w"), strict=True)
                    ),
                    "接续两次回放不符",
                )
                if year:
                    with patch.object(cb.cr, "DIR", folder):
                        cb.verify_prefix(daily, orders, name, year)
                key = dict(begin=year, algo=name)
                h = daily[daily.day >= fs.LAST].copy()
                h["total"] = h.nav
                h["nav"] = h.nav / h.nav.iat[0]
                for k in ("n", "w"):
                    h[k] -= h[k].iat[0]
                all_daily.append(h.assign(**key))
                a, c, equity, dd = rolling.stats(
                    h.nav.to_numpy(), h.n.to_numpy(), h.w.to_numpy(), 0, len(h)
                )
                scores.append(
                    dict(
                        **key,
                        n=int(a),
                        w=int(c),
                        win=c / a if a else np.nan,
                        equity=equity,
                        dd=dd,
                        sessions=n - seam - 1,
                        full=h.total.iat[-1],
                    )
                )
                if orders.empty:
                    require(a == 0, "无订单却有平仓")
                    continue
                after = orders[
                    (orders.signal >= fs.LAST)
                    | (
                        orders.entry.ne("")
                        & (orders.exit.eq("") | orders.exit.gt(fs.LAST))
                    )
                ].copy()
                verify_deals(b, after)
                require(
                    int(after.exit.gt(fs.LAST).sum()) == a
                    and after.net.gt(0).sum() == c,
                    "接续平仓错误",
                )
                if len(after):
                    all_trades.append(after.assign(**key))
    dest = b.a.dest
    result = pd.DataFrame(scores)
    trades = (
        pd.concat(all_trades, ignore_index=True)
        if all_trades
        else pd.DataFrame(columns=["algo", "begin", "signal", "entry", "exit"])
    )
    table(dest / "orders.parquet", trades)
    table(dest / "daily.parquet", pd.concat(all_daily, ignore_index=True))
    table(dest / "comparison.csv", result)
    table(dest / "decisions.csv", pd.DataFrame(choices))
    fr.record(b.a, trades)
    print(
        result.loc[
            result.begin.isin([0, 2022])
            & result.algo.isin(["r23400", "s510", "b_r1104"])
        ]
        .round(6)
        .to_string(index=False),
        flush=True,
    )
    return trades.entry.ne("").any()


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
            extended = cb.compose(a, b, start, frame)
            states, history = bc.classify(extended)
            table(a.dest / "states.csv", history[history.day >= fs.LAST])
            proof = replay(extended, states, config)
    fields = [
        "states.csv",
        "orders.parquet",
        "daily.parquet",
        "comparison.csv",
        "decisions.csv",
        "selected.csv",
        "effective_risks.csv",
        "seam_risk.csv",
    ]
    if proof:
        fields += ["proof.parquet", "ledger.csv"]
    baseline = cb.DIR / last
    audit = json.loads((baseline / "audit.json").read_bytes())
    require(
        audit["through"] == last
        and audit["source"] == digest(source / "source/complete.json")
        and audit["locked"] == digest(cb.LOCK),
        "线上接续对照不可用",
    )
    old = pd.read_csv(nested.read(baseline, "comparison.csv"))
    both = pd.concat(
        [old[old.algo.eq("online")], pd.read_csv(a.dest / "comparison.csv")],
        ignore_index=True,
    )
    require(len(both[both.algo == "online"]) == 6, "线上比较起点不完整")
    table(a.dest / "against_online.csv", both)
    fields.append("against_online.csv")
    dump(
        a.dest / "audit.json",
        dict(
            locked=digest(LOCK),
            through=last,
            days=cfg["days"][1:],
            dossiers=bool(proof),
            source=audit["source"],
            files={k: digest(a.dest / k) for k in fields},
        ),
    )


def main():
    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("--last", choices=("20261215", "20261216"))
    opt = cli.parse_args()
    if opt.last:
        run(opt.last)
    else:
        freeze()


if __name__ == "__main__":
    main()
