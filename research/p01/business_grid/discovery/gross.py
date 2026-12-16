"""按用户更新的目标，独立保存零费用数据。原有研究和生产参数不变。"""

from contextlib import contextmanager
from functools import partial
from unittest.mock import patch
import numpy as np
import pandas as pd

from ..settings import require
from .common import ROOT, table, dump, init, digest
from . import (
    metrics,
    manual,
    fixed,
    independent,
    panel,
    reference,
    assessment,
    exits,
    tradepack,
)

DIR = ROOT / "gross"
TOL = 1e-12
MAIN = "all"
SCOPES = ("all", "repaired", "pool", "repaired_pct", "old", "conservative", "by_date")
METRICS = ["n", "w", "win", "equity", "dd"]


def clean(trades):
    if len(trades):
        trades.loc[trades.net.abs() < TOL, "net"] = 0.0
        valid = trades[trades.net.notna()]
        require((valid.entry < valid.exit).all(), "T+1 未满足")
    return trades


def measure(daily, trades, start=None, end=None):
    start = start or str(daily.day.iloc[0])
    end = end or str(daily.day.iloc[-1])
    s = metrics.period(daily, trades, start, end)
    return {k: s[k] for k in METRICS}


def split(daily, trades, first=2022):
    last = first + 4
    result = measure(daily, trades)
    for label, y0, y1 in [
        ("train", first, first + 2),
        ("late", first + 3, last),
        *[(str(y), y, y) for y in range(first, last + 1)],
    ]:
        stats = measure(daily, trades, f"{y0}0101", f"{y1}1231")
        result.update({label + "_" + k: v for k, v in stats.items()})
    require(
        abs(result["train_equity"] * result["late_equity"] - result["equity"]) < 1.0e-8,
        "净值接续有误",
    )
    return result


def exact(account, rule, **opts):
    h, o = account.run(rule, cost=0.0, **opts)
    return h, clean(o)


@contextmanager
def frictionless():
    zero = partial(exits.trade_book, side=1.0)
    with (
        patch.object(tradepack, "SIDE", 1.0),
        patch.object(assessment, "SIDE", 1.0),
        patch.object(exits, "trade_book", zero),
        patch.object(assessment, "ROOT", DIR),
    ):
        yield


def baseline():
    init()
    assets = panel.assets()
    model = manual.Account(assets)
    p = assets.p
    if not hasattr(assets.risk, "old"):
        assets.risk.old = np.zeros_like(p.valid)
    group = independent.Peer(p, assets.waves)
    days = independent.input_series(p)
    src = ROOT / "fixed/selections.parquet"
    data = pd.read_parquet(src)
    data = data[data.book.eq("base")].copy()
    data[["t", "j"]] = data[["t", "j"]].astype(int)
    records = []
    series = []
    tickets = []
    largest = 0.0
    for name in SCOPES:
        for mode, frame in data.groupby("algo", sort=False):
            rule = reference.set_control(model, name, mode, data)
            hist, orders = exact(model, rule, keep_misses=True)
            chosen = fixed.eligible(frame, assets.risk, name)
            with patch.object(independent, "COST", 0.0):
                raw, nav = independent.replay(p, days, group, chosen)
            clean(raw)
            require(
                len(hist) == len(nav) == 1192
                and hist.day.to_list() == nav.day.to_list(),
                "日期不一致",
            )
            diff = float(np.abs(hist.nav.to_numpy() - nav.nav.to_numpy()).max())
            largest = max(diff, largest)
            require(diff < 1e-8, f"固定方案逐日净值不一致 {name} {mode} {diff}")
            q = orders[orders.net.notna()]
            s = raw[raw.net.notna()]
            for col in ("code", "signal", "entry", "exit"):
                require(
                    q[col].tolist() == s[col].tolist(), f"{name} {mode} {col}逐笔不一致"
                )
            require(np.allclose(q.net, s.net, rtol=0, atol=1e-10), "逐笔收益不同")
            record = dict(algo=mode, pool=name, market="full", book="base")
            records.append(
                {
                    **record,
                    **split(hist, orders),
                    "signals": int(chosen.t.nunique()),
                    "max_error": diff,
                }
            )
            series.append(hist.assign(**record))
            tickets.append(orders.assign(**record))
        print("verified", name, len(records), largest, flush=True)
    dest = DIR / "fixed"
    result = pd.DataFrame(records)
    table(dest / "summary.csv", result)
    table(dest / "orders.parquet", metrics.joined(tickets))
    table(dest / "accounts.parquet", metrics.joined(series))
    orig = pd.read_csv(ROOT / "fixed/summary.csv", float_precision="round_trip")
    orig = orig[
        (orig.book == "base") & (orig.market == "full") & (orig.algo == "online")
    ].set_index("pool")
    front = result[result.algo == "online"].set_index("pool")
    require(int(front.loc["old", "n"]) == 96, "线上原回放没有复现")
    for name in front.index:
        require(front.loc[name, "n"] == orig.loc[name, "n"], "零费率不能改变信号或笔数")
    dump(
        dest / "reconciliation.json",
        dict(
            cost=0,
            independent=True,
            max_daily_error=largest,
            pairs=len(result),
            source=digest(src),
        ),
    )
    print(
        front[["n", "w", "win", "equity", "dd", "late_equity", "late_dd"]].to_string(),
        flush=True,
    )


if __name__ == "__main__":
    baseline()
