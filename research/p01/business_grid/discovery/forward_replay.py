"""延伸段使用已登记的参数和分支顺序，分别从已持仓状态、空仓状态复核。"""

from unittest.mock import patch
import argparse
import json
import numpy as np
import pandas as pd
from . import (
    forward_panel as fp,
    forward_source as fs,
    gross,
    manual,
    strict,
    recipes,
    reference,
    vicinity as v,
)
from .common import init, table, dump, digest
from ..settings import require


def attach(a):
    folder = a.dest
    info = json.loads((folder / "signal_check.json").read_bytes())
    require(
        info["lock"] == fs.HASH
        and all(digest(folder / k) == h for k, h in info["files"].items()),
        "截面改动",
    )
    a.market = pd.read_csv(folder / "market.csv", dtype={"day": str})
    a.p.valid &= ~a.risk.morning
    dataset = manual.Account(a)
    dataset.index = a.prices
    dataset.low = a.p.low
    old = reference.set_control(dataset)
    q = pd.read_csv(folder / "online.csv", dtype={"day": str})
    for row in q.itertuples():
        dataset.series[0, row.t - a.begin] = row.j
        if row.j >= 0:
            dataset.wave[row.t, row.j] = row.wave
    details = pd.read_csv(strict.ROOT / "focus/templates.csv")
    ac = manual.Account(a)
    ac.index = a.prices
    ac.low = a.p.low
    ac.mode = "priority"
    ac.scope = "all"
    ac.wave = np.full_like(a.p.valid, -1, dtype=np.int16)
    ac.theme = ac.wave.copy()
    ac.quality = np.zeros_like(ac.wave, dtype=np.uint8)
    tags = pd.read_parquet(folder / "eligible.parquet")
    for key in ("wave", "theme", "quality"):
        getattr(ac, key)[tags.t, tags.j] = tags[key]
    ac.series = np.full((len(details), a.stop - a.begin), -1, np.int16)
    ac.gates = np.ones((1, ac.series.shape[1]), bool)
    rows = pd.read_csv(folder / "selected.csv", dtype={"day": str})
    ac.series[rows.expert, rows.t - a.begin] = rows.j
    ac.sells = list(
        pd.concat([v.policies(a, k)[-1] for k in v.AT]).itertuples(index=False)
    )
    gap = sorted({cap for k in v.AT for cap in v.levels(k)[1]["开盘上限"]})
    options = {}
    for e in rows.expert.unique():
        meta = details.iloc[e]
        sell = ac.sells[meta.sell]
        require(
            (meta.开盘上限, meta.持有, meta.止盈, meta.止损, meta.signals)
            == (gap[meta.cap], sell.hold, sell.take, sell.stop, sell.signals),
            "年度卖点不符",
        )
        options[e] = manual.Rule(int(e), 0, int(meta.cap), int(meta.sell))
    assignments = {}
    for key, sequence in fs.verify()["order"].items():
        decisions = {}
        for i, d in enumerate(a.market.day):
            for expert in sequence:
                if ac.series[expert, i] >= 0:
                    decisions[d] = options[expert]
                    break
        assignments[key] = (ac, decisions, gap)
    assignments["online"] = (dataset, old, recipes.GAPS)
    return assignments


def history(name):
    src = "handoff" if name.startswith(("variable", "fixed")) else "focus"
    home = strict.ROOT / src

    def get(f):
        q = pd.read_parquet(home / f)
        return q[(q.algo == name) & (q.begin == 2022)].copy()

    orig = get("daily.parquet")
    orders = get("orders.parquet")
    at = orig.iloc[-1]
    require(at.day == fs.LAST and at.bids == 0, "存在未衔接拟单")
    if at.positions:
        bid = orders.loc[orders.entry.ne("") & orders.exit.eq("")]
        require(len(bid) == 1, "未平仓不唯一")
        return orig, bid.signal.iat[0]
    return orig, fs.LAST


def verify(daily, trades, a, prior, first):
    p = a.p
    z = prior[prior.day.ge(first)]
    old = daily[daily.day.le(fs.LAST)]
    for key in ("positions", "pending", "bids"):
        require(np.array_equal(z[key], old[key]), "交界账户状态不同 " + key)
    if len(z):
        require(
            np.allclose(
                z.nav / z.nav.iat[0],
                old.nav / old.nav.iat[0],
                rtol=1.0e-11,
                atol=1.0e-12,
            ),
            "交界净值不同",
        )
    for rec in trades.itertuples():
        if not rec.entry:
            continue
        t, j = p.pos[rec.entry], rec.j
        require(
            rec.t == t - 1
            and p.days[rec.t] == rec.signal
            and not a.risk.all[rec.t, j]
            and not a.risk.morning[t, j]
            and not p.halted[t, j],
            "信号或开盘风险异常",
        )
        require(
            rec.wave < 0 or a.waves[rec.wave].confirmed < rec.t, "使用尚未确认的同群"
        )
        if rec.exit:
            d = p.pos[rec.exit]
            require(
                d > t
                and rec.entry <= rec.exit_signal < rec.exit
                and p.open[d, j] > p.floor[d, j],
                "卖出违反时序或跌停",
            )
            require(
                abs(p.aopen[d, j] / p.aopen[t, j] - 1 - rec.net) < 1.0e-11,
                "开盘复权收益有误",
            )
    for z in daily.itertuples():
        if z.positions:
            require(not z.bids, "持仓时生成买单")


def record(a, trades):
    from . import link_check

    needed = trades[trades.algo.ne("online") & trades.entry.ne("")]
    if needed.empty:
        return
    key = int(pd.read_csv(a.dest / "selected.csv").t.min())
    rows = pd.read_parquet(a.dest / f"attribution_{key}.parquet")
    chosen = needed[link_check.KEY].drop_duplicates()
    subset = chosen.merge(rows, on=link_check.KEY, validate="one_to_one")
    require(len(subset) == len(chosen), "延伸归属凭证缺失")
    with patch.object(link_check, "OUT", a.dest):
        ledger = link_check.records(a, subset)
    proof = needed.merge(
        ledger,
        on=[*link_check.KEY, "signal", "code", "verified", "clear"],
        validate="many_to_one",
    )
    require(
        len(proof) == len(needed) and proof.last_input.lt(proof.signal).all(),
        "延伸证据未对齐",
    )
    table(a.dest / "ledger.csv", ledger)
    table(a.dest / "proof.parquet", proof)


def run(a):
    plan = attach(a)
    figures = []
    daily = []
    trades = []
    for key, (ac, rules, gap) in plan.items():
        prior, first = history(key)
        orig = gross.measure(prior, pd.DataFrame())
        for resume in (True, False):
            begin = a.p.pos[first] if resume else a.cut + 1
            with patch.object(recipes, "GAPS", gap):
                h, o = gross.exact(ac, rules, begin=begin, keep_misses=True)
            if resume:
                verify(h, o, a, prior, first)
            else:
                verify(h, o, a, prior, fs.LAST + "1")
            short = gross.measure(h, o, a.p.days[a.cut + 1])
            if not short["n"]:
                short["win"] = np.nan
            figures.append(
                dict(
                    algo=key,
                    resume=resume,
                    first=a.p.days[a.cut + 1],
                    last=a.p.days[-1],
                    held=int(h.positions.iat[-1]),
                    **short,
                )
            )
            e = h[h.day.gt(fs.LAST)].copy()
            e["nav"] = e.nav / (h.nav[h.day.eq(fs.LAST)].iat[0] if resume else 1)
            e["cash"] = e.cash / (h.nav[h.day.eq(fs.LAST)].iat[0] if resume else 1)
            daily.append(e.assign(algo=key, resume=resume))
            if len(o):
                trades.append(o.assign(algo=key, resume=resume))
            if resume:
                require(
                    abs(
                        e.nav.iat[-1] * orig["equity"]
                        - prior.nav.iat[-1] * short["equity"]
                    )
                    < 1.0e-10,
                    "交界总收益不一致",
                )
    result = pd.DataFrame(figures)
    day = pd.concat(daily, ignore_index=True)
    orders = pd.concat(trades, ignore_index=True) if trades else pd.DataFrame()
    table(a.dest / "daily.parquet", day)
    table(a.dest / "orders.parquet", orders)
    table(a.dest / "extension.csv", result)
    if len(orders):
        record(a, orders)
    dump(
        a.dest / "replay.json",
        dict(
            lock=fs.HASH,
            first=a.p.days[a.cut + 1],
            last=a.p.days[-1],
            seal={
                k: digest(a.dest / k)
                for k in ("extension.csv", "daily.parquet", "orders.parquet")
            },
        ),
    )
    print(result.to_string(index=False), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--last", default="20261215")
    opt = parser.parse_args()
    init()
    run(fp.build(opt.last))


if __name__ == "__main__":
    main()
