"""统一的单仓回放与逐笔核对。年度、按状态及固定月度方法可共用独立观察。"""

from time import perf_counter
from unittest.mock import patch
import sys
import numpy as np
import pandas as pd
from . import (
    bank,
    nested,
    period_bank as pb,
    pilots,
    rank_choose as ch,
    rank_exposure as exp,
    rank_full,
    rank_proof as proof,
    rank_train as tr,
    roster_semantics,
    single_rank as sr,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = sr.DIR / "focus"
WATCH = ("s510", "r23400", "r23436", "r23700", "r8160", "r44232", "c105")
FITTED = (0, 24, 48, 504, 1008)
NAMES = WATCH + tuple("auto" + str(x) for x in FITTED)


def names(early):
    return WATCH if early else NAMES


def choices(early):
    q, x, flags, dates = sr.schedules(early)
    q = q[~q.keep_slot].reset_index(drop=True)
    ids = q.reset_index().set_index("plan").loc[list(WATCH), "index"].to_numpy(np.int32)
    path = np.repeat(ids[:, None], len(dates), axis=1)
    if not early:
        with np.load(nested.read(ch.DIR, "chosen.npz")) as f:
            require(
                (f["variant"][list(FITTED)] == 0).all()
                and np.array_equal(f["days"], dates),
                "自动选取未按主设定",
            )
            path = np.vstack([path, f["indices"][list(FITTED)]])
    t = np.arange(len(dates))
    group = q.group.to_numpy()[path]
    gate = q.gate.to_numpy()[path]
    ranks = np.stack([x[group, i, t] for i in (0, 1)], axis=1)
    valid = flags[gate[:, None, :], ranks, t[None, None, :]] & (ranks >= 0)
    active = np.where(valid, ranks, -1).astype(np.int16)
    return q, dates, path, ranks, valid, active


def build(early):
    q, days, chosen, ranks, valid, active = choices(early)
    base = max(0, days.searchsorted("20180101") - 1) if early else 0
    mask, full = tr.masks(days[base:], proof.clock())
    allow = np.full((len(chosen), len(days)), -1, np.int16)
    allow[:, base:] = np.where(mask[0], active[:, 1, base:], active[:, 0, base:])
    portion = np.ones(len(days), bool)
    portion[base:] = full[0]
    position = np.zeros(len(days), int)
    position[base:] = mask[0]
    k = np.arange(len(days))
    signals = []
    for i, label in enumerate(names(early)):
        signals.append(
            pd.DataFrame(
                dict(
                    algo=label,
                    signal=days,
                    idx=chosen[i],
                    plan=q.plan.to_numpy()[chosen[i]],
                    rank1=ranks[i, 0],
                    rank2=ranks[i, 1],
                    position=position + 1,
                    expert=ranks[i, position, k],
                    enabled=valid[i, position, k],
                    method=allow[i],
                    quota=np.where(portion, 1.0, 0.5),
                )
            )
        )
    return pd.concat(signals, ignore_index=True), allow, portion


def metrics(data, label, year):
    nav = data.nav.to_numpy()
    n = data.n.iat[-1]
    w = data.w.iat[-1]
    return dict(
        begin=year,
        algo=label,
        n=n,
        w=w,
        win=w / n if n else np.nan,
        equity=nav[-1],
        dd=1 - (nav / np.maximum.accumulate(nav)).min(),
    )


def audit(b):
    manual = pd.read_parquet(nested.read(rank_full.DIR, "population.parquet"))
    manual = manual[(manual.version == 0) & (manual.begin >= 2022)].rename(
        columns={"plan": "algo"}
    )
    annual = pd.read_csv(nested.read(tr.DIR / "review", "performance.csv"))
    annual["algo"] = "auto" + annual.model.astype(str)
    columns = ["algo", "begin", *bank.DAILY]
    reference = pd.concat(
        [manual[columns], annual[columns]], ignore_index=True
    ).set_index(["algo", "begin"])
    evaluate_paths(b, reference)


def evaluate_paths(b, reference):
    from . import utility

    timer = perf_counter()
    cal = proof.clock()
    signals, routes, portion = build(False)
    ids = np.arange(len(NAMES))
    comp = []
    daily = []
    orders = []
    for year in range(2022, 2027):
        start = max(0, b.stamp(str(year) + "0101") - 1)
        end = len(b.dates)
        raw = bank.exposures(routes, b.picks, b.sold, b.opening, b.mark, start, end)
        frame = bank.summarize(raw).assign(method=ids, rank=0, plan=NAMES, begin=year)
        hist, tickets = sr.inspect(b, routes, frame, ids, start, end)
        for i, label in enumerate(NAMES):
            h = hist[hist.id == i]
            tx = tickets[tickets.id == i]
            z = signals[
                (signals.algo == label) & (signals.signal >= b.dates[start])
            ].copy()
            require(
                np.array_equal(h.day, z.signal) and (z.method.eq(-1) | z.enabled).all(),
                "非授权时点",
            )
            tickets_for_day = np.where(
                z.method >= 0, b.picks[z.method.to_numpy(), np.arange(start, end)], -1
            )
            held = False
            expected = []
            entries = set(tx.entry)
            exits = set(tx.exit)
            for t, row in enumerate(z.itertuples()):
                if row.signal in exits:
                    require(held, "提前卖出")
                    held = False
                if row.signal in entries:
                    require(row.signal not in exits and not held, "同开盘换仓")
                    held = True
                if not held and tickets_for_day[t] >= 0:
                    expected.append((row.signal, row.method, tickets_for_day[t]))
            require(
                expected
                == list(
                    tx[["signal", "expert", "j"]].itertuples(index=False, name=None)
                ),
                "拟单未与当晚状态吻合",
            )
            ledger = exp.independent(h, tx, z.quota.to_numpy())
            ledger = ledger.assign(
                algo=label,
                begin=year,
                day=h.day.to_numpy(),
                quota=z.quota.to_numpy(),
                n=h.n.to_numpy(),
                w=h.w.to_numpy(),
            )
            m = metrics(ledger, label, year)
            require(
                np.allclose(
                    [m[k] for k in bank.DAILY],
                    reference.loc[(label, year), bank.DAILY].to_numpy(float),
                    rtol=1e-10,
                    atol=1e-10,
                ),
                "独立审计与原统计不符",
            )
            accepted = tx.drop(columns=["position", "plan", "algo"]).merge(
                z, how="left", on=["signal", "expert"], validate="one_to_one"
            )
            require(
                len(accepted) == len(tx) and accepted.method.notna().all(),
                "拟单未对应至发出名单",
            )
            accepted["account_return"] = accepted.net * accepted.quota
            orders.append(accepted)
            daily.append(ledger)
            comp.append(m)
        print(year, len(orders), round(perf_counter() - timer, 2), flush=True)
    tx = pd.concat(orders, ignore_index=True)
    targets = {
        "signals.parquet": signals,
        "calendar.csv": cal,
        "templates.csv": pilots.attributes(b),
        "orders.parquet": tx,
        "daily.parquet": pd.concat(daily, ignore_index=True),
        "comparison.csv": utility.annotate(pd.DataFrame(comp)),
    }
    for f, v in targets.items():
        table(DIR / f, v)
    ledger = pilots.check_proofs(b.a, tx, DIR)
    dump(
        DIR / "audit.json",
        dict(
            paths=len(comp),
            plans=len(tx),
            unique=len(ledger),
            direct=int(ledger.verified.sum()),
            files={
                s: digest(DIR / s) for s in (*targets, "ledger.csv", "proof.parquet")
            },
        ),
    )
    print("confirmed", len(tx), len(ledger), int(ledger.verified.sum()), flush=True)


def main():
    init()
    if "review" in sys.argv:
        with patch.object(roster_semantics.roster_audit, "outpath", lambda _: DIR):
            roster_semantics.review("rank_focus")
        return
    with pb.assets(False) as b:
        audit(b)


if __name__ == "__main__":
    main()
