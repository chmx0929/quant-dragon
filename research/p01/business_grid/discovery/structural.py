"""用同一套开盘、风险、空仓重启口径拆解 P01、纯行业、恢复多头日和细概念替换。"""

from unittest.mock import patch
import json
import numpy as np
import pandas as pd
from ..settings import require, OUT
from . import reviewed, strict, independent, fixed, gross, manual, reference, panel
from .common import init, dump, table, digest, ROOT

FOLDER = strict.ROOT / "structural"


def source():
    path = reviewed.DEST / "bridge/selected.parquet"
    require(
        digest(path)
        == json.loads((path.parent / "checks.json").read_bytes())["selected"],
        "替换候选变动",
    )
    links = pd.read_parquet(path)
    direct = pd.read_parquet(ROOT / "fixed/selections.parquet")
    bases = direct[
        direct.book.eq("base")
        & direct.algo.isin(["online", "sector", "linked_online", "industry_strong"])
    ]
    keep = links.columns.intersection(bases.columns)
    return pd.concat([links[keep], bases[keep]], ignore_index=True)


def run(a, q):
    account = manual.Account(a)
    days = independent.input_series(a.p)
    peer = independent.Peer(a.p, a.waves)
    results = []
    ledgers = []
    histories = []
    n = 0
    for mode, case in q.groupby("algo", sort=False):
        x = fixed.eligible(case, a.risk, "all")
        rule = reference.set_control(account, "all", mode, q)
        daily, orders = gross.exact(account, rule, keep_misses=True)
        with patch.object(independent, "COST", 0.0):
            trades, path = independent.replay(a.p, days, peer, x)
        err = float(np.max(np.abs(daily.nav.to_numpy() - path.nav.to_numpy())))
        require(
            err < 1.0e-8 and orders.net.count() == trades.net.count(),
            "独立核算未复现 " + mode,
        )
        for year in range(2022, 2027):
            begin = max(a.begin, int(np.searchsorted(a.p.days, str(year) + "0101")) - 1)
            h, o = (
                gross.exact(account, rule, begin=begin, keep_misses=True)
                if begin > a.begin
                else (daily, orders)
            )
            bought = o[o.entry.ne("")]
            t, j = bought.t.to_numpy(int), bought.j.to_numpy(int)
            require(
                not a.risk.all[t, j].any() and not a.risk.morning[t + 1, j].any(),
                "过滤遗失",
            )
            stamp = dict(algo=mode, begin=year)
            part = x[x.t >= begin]
            results.append(
                dict(
                    **stamp,
                    **gross.measure(h, o),
                    signals=part.t.nunique(),
                    bull_signals=part[part.bull].t.nunique(),
                    bull_entries=int(bought.bull.sum()),
                    max_error=err,
                )
            )
            ledgers.append(o.assign(**stamp))
            histories.append(h.assign(**stamp))
        n += 1
    summaries = pd.DataFrame(results)
    p01 = pd.read_csv(strict.ROOT / "fixed/controls.csv", float_precision="round_trip")
    ref = summaries[summaries.algo.eq("online")]
    require(
        all(
            np.allclose(ref[k], p01[k], rtol=1.0e-10, atol=1.0e-10)
            for k in gross.METRICS
        ),
        "平台对照口径发生变化",
    )
    require(not ref.bull_signals.any(), "出现了可用历史多头证据，需要重新诊断")
    market = pd.read_csv(OUT / "market_days.csv", dtype={"day": str})
    market["year"] = market.day.str[:4]
    mapping = market[["year", "day", "bull", "stamp"]].copy()
    mapping["observed"] = mapping.stamp.notna()
    mapping["bull_observed"] = mapping.bull & mapping.observed
    table(
        FOLDER / "coverage.csv",
        mapping.groupby("year")
        .agg(
            days=("day", "size"),
            bull=("bull", "sum"),
            observed=("observed", "sum"),
            bull_observed=("bull_observed", "sum"),
        )
        .reset_index(),
    )
    table(FOLDER / "comparison.csv", summaries)
    table(FOLDER / "orders.parquet", pd.concat(ledgers, ignore_index=True))
    table(FOLDER / "daily.parquet", pd.concat(histories, ignore_index=True))
    record = dict(
        models=n,
        accounts=len(summaries),
        max_error=summaries.max_error.max(),
        hashes={
            f: digest(FOLDER / f)
            for f in [
                "coverage.csv",
                "comparison.csv",
                "orders.parquet",
                "daily.parquet",
            ]
        },
    )
    dump(FOLDER / "audit.json", record)
    print(record, flush=True)


def main():
    init()
    require(gross.DIR == strict.ROOT, "需以 reviewed strict 运行")
    run(panel.assets(), source())


if __name__ == "__main__":
    main()
