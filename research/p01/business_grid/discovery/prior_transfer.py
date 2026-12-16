"""把 2017—2021 年单独筛出的参数原样后移，按同一指标与 P01 比较。"""

import argparse
import json
from dataclasses import asdict
import pandas as pd
from . import (
    prior_grid as pg,
    prior_features as pf,
    panel,
    manual,
    gross,
    gross_verify,
    metrics,
    gross_sweep as gs,
    local_choice,
    recipes,
    reference,
)
from ..settings import require
from .common import init, table, dump, digest


def translate(rule, markets, exits):
    return manual.Rule(
        rule.entry,
        int(markets.after.iat[rule.market]),
        rule.cap,
        int(exits.after.iat[rule.sell]),
    )


def coords(folder):
    meta = json.loads((folder / "acceptance.json").read_bytes())
    for file, key in meta["sha256"].items():
        require(digest(folder / file) == key, "早期资料已变化 " + file)
    data = pd.read_csv(folder / "best.csv")
    return {
        pg.year_name(r.objective): manual.Rule.from_row(r)
        for r in data.itertuples()
        if r.objective != "same_dd"
    }


def run(modes, kind="prior"):
    root = pg.DEST / "sweeps/all" / kind
    market = pd.read_csv(pg.DEST / "market_map.csv")
    exits = pd.read_csv(pg.DEST / "exit_map.csv")
    recent = panel.assets()
    history = pf.assets()
    ac = manual.Account(recent)
    entries = {}
    previous = {}
    out = {}
    report = []
    daily = []
    orders = []
    mapping = []
    for mode in modes:
        ordered = coords(root / mode)
        previous[mode] = ordered
        entries[mode] = {
            key: translate(value, market, exits) for key, value in ordered.items()
        }
        for key, rule in ordered.items():
            nxt = entries[mode][key]
            require(
                ac.labels[nxt.market] == pf.AVAILABLE[rule.market]
                and vars_for_sale(rule.sell) == ac.sells[nxt.sell]._asdict(),
                "前后坐标映射错误",
            )
            mapping.append(
                dict(
                    mode=mode,
                    name=key,
                    prior_market=rule.market,
                    prior_sell=rule.sell,
                    **asdict(nxt),
                )
            )

    def add(h, o, origin, mode, name, year, part, extra):
        key = dict(source=origin, mode=mode, choice=name, year=year, segment=part)
        stats = gross.measure(h, o)
        for y in range(int(h.day.iat[0][:4]), int(h.day.iat[-1][:4]) + 1):
            stats.update(
                {
                    str(y) + "_" + k: v
                    for k, v in gross.measure(
                        h, o, str(y) + "0101", str(y) + "1231"
                    ).items()
                }
            )
        report.append({**key, **extra, **stats})
        daily.append(h.assign(**key))
        if len(o):
            orders.append(o.assign(**key))

    with pg.activate():
        ac0 = manual.Account(history)
        for mode in modes:
            ac0.attach(mode, "all", kind, pg.entries(mode, "all", kind))
            out[mode] = ac0.rules
            for key, rule in previous[mode].items():
                if key in ("pick19", "pick20", "return19", "return20"):
                    y = 2000 + int(key[-2:])
                    h, o = gross.exact(
                        ac0, rule, begin=local_choice.begin_on(history, y + 1)
                    )
                    add(
                        h,
                        o,
                        mode,
                        mode,
                        key,
                        y,
                        "early_test",
                        gross_verify.archived(ac0, rule),
                    )
                if key in ("pick21", "full", "65_15"):
                    h, o = gross.exact(ac0, rule)
                    add(
                        h,
                        o,
                        mode,
                        mode,
                        key,
                        2021,
                        "early_fit",
                        gross_verify.archived(ac0, rule),
                    )
    for mode in modes:
        ac.attach(mode, "all", "lagged", gs.entries(mode, "all", "lagged"))
        require(ac.rules.equals(out[mode]), "买入规则被更改")
        for source, choices in entries.items():
            for k, rule in choices.items():
                if k not in (
                    "pick19",
                    "pick20",
                    "pick21",
                    "65_15",
                    "full",
                    "return19",
                    "return20",
                ):
                    continue
                y = 2000 + int(k[-2:]) if k.startswith(("pick", "return")) else 2021
                h, o = gross.exact(ac, rule)
                add(
                    h, o, source, mode, k, y, "forward", gross_verify.archived(ac, rule)
                )
    rule = reference.set_control(ac, "all")
    h, o = gross.exact(ac, rule)
    add(h, o, "online", "online", "online", 2026, "forward", {})
    dest = gross.DIR / "transfer" / kind
    z = pd.DataFrame(report)
    table(dest / "summary.csv", z)
    table(dest / "mapping.csv", pd.DataFrame(mapping))
    table(dest / "daily.parquet", metrics.joined(daily))
    table(dest / "orders.parquet", metrics.joined(orders))
    subset = z[
        z.source.eq(z["mode"])
        & z.choice.isin(["pick19", "pick21", "online", "full", "65_15"])
    ]
    print(
        subset[["source", "choice", "segment", "n", "win", "equity", "dd"]]
        .round(5)
        .to_string(index=False),
        flush=True,
    )
    dump(
        dest / "check.json",
        dict(
            routes=len(mapping),
            replays=len(z),
            caps=list(map(int, recipes.GAPS)),
            frozen=True,
            source=digest(dest / "mapping.csv"),
        ),
    )


def vars_for_sale(key):
    return list(pg.restrict_grid().itertuples(index=False))[key]._asdict()


def main():
    c = argparse.ArgumentParser()
    c.add_argument("--modes", nargs="+", choices=pf.ELIGIBLE, default=pf.ELIGIBLE)
    opts = c.parse_args()
    init()
    run(opts.modes)
