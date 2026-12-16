"""独立回放选出的规则。同一坐标调换分类，检验邻近档、交易约束和跨段变化。"""

import argparse
from collections import defaultdict

import numpy as np
import pandas as pd

from . import auction_data, audit, by_strategy as ds, capacity, design, events
from . import (
    extensions,
    full_cross as fc,
    halt,
    inside,
    kernel,
    replay,
    search,
    stress,
    summarize,
)
from .attribution import CORE
from .settings import OUT, check, require

ROOT = OUT / "evaluation"


def neighbors(b, s):
    """同一结构内逐轴替换。数值轴另标相邻一档，原生买点不启用额外价格，保留条件适用组合。"""
    entries = [
        ("pool", 0, design.POOLS, False),
        ("gate", 1, design.LEGACY if b[6] else design.GATES, False),
        ("rank", 2, range(len(design.RANKS)), False),
    ]
    if not b[6]:
        entries.extend(
            [
                ("low", 3, design.LOW, True),
                ("high", 4, design.HIGH, True),
                ("gap", 5, design.GAP, True),
            ]
        )
    for i, (name, axis) in enumerate(design.STOCK_AXES.items()):
        entries.append((name, i + 7, axis, i > 1))
    exits = [
        (
            "sell",
            0,
            (19, 23) if s[4] else tuple(k for k in design.SELLS if k != 23),
            False,
        )
    ]
    if s[0] not in (20, 21, 22):
        exits.extend(
            [
                ("trail", 1, design.TRAIL, True),
                ("hold", 2, design.HOLD, True),
                ("protect", 3, design.PROTECT, True),
            ]
        )
    if s[4]:
        exits.extend([("tp", 4, (5, 8, 12), True), ("sl", 5, (3, 5, 7), True)])
    rows, buys, sells = [], [], []
    for direction, axes in enumerate((entries, exits)):
        for name, k, axis, ordered in axes:
            now = (b, s)[direction][k]
            loc = list(axis).index(now)
            for i, v in enumerate(axis):
                if v == now:
                    continue
                target = (b.copy(), s.copy())
                target[direction][k] = v
                buys.append(target[0])
                sells.append(target[1])
                rows.append(
                    dict(
                        axis=name,
                        old=now,
                        value=v,
                        numeric=ordered,
                        adjacent=ordered and abs(loc - i) == 1,
                    )
                )
    return pd.DataFrame(rows), np.array(buys), np.array(sells)


def read_best(stage, mode):
    if stage == "cross":
        root = ds.LAYERS / mode
        return pd.read_csv(root / "verified.csv")
    if stage == "grid":
        root = search.GRID if mode in extensions.MAIN else extensions.ROOT
        frame = pd.read_csv(root / f"strategy_base_{mode}" / "winners.csv")
        frame["stock_id"] = fc.DEFAULT
        return summarize.describe(frame, *design.grid("strategy"))
    raise KeyError(stage)


def by_target(source, choice, x, b, s, own):
    label = f"{source}_{choice}"
    folder = own / choice / x.mode
    data, h, o, stopped = replay.bundle(folder, x, b, s)
    stat = audit.summary(h, o)
    info = dict(label=label, source=source, choice=choice, mode=x.mode)
    pieces = audit.slices(h, o).reset_index()
    rows = [dict(**info, **part) for part in pieces.to_dict("records")]
    summary = dict(
        **info,
        **stat,
        **stopped,
        **stress.underwater(h),
        train=data[2],
        screen=data[3],
        r25=data[3] / data[2] - 1,
        r26=data[0] / data[3] - 1,
        later=data[0] / data[2] - 1,
        n_train=data[6],
        n25=data[8],
        n26=data[4] - data[8] - data[6],
    )
    near, buy, sell = neighbors(b, s)
    values, _ = summarize.evaluate(x, buy, sell)
    for key, v in info.items():
        near[key] = v
    for j, key in enumerate(kernel.FIELDS):
        near[key] = values[:, j]
    near["parent"] = stat["equity"]
    near["later"] = near.equity / near.train - 1
    near["r26"] = near.equity / near.screen - 1
    near["win"] = near.w / np.maximum(near.n, 1.0)
    return data, h, rows, summary, near


def local_stats(q):
    rows = []
    reference = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"]
    for keys, g in q.groupby(["source", "choice", "mode"]):
        for scope, f in [
            ("adjacent", g[g.adjacent]),
            ("price", g[g.numeric]),
            ("all", g),
        ]:
            if not len(f):
                continue
            rows.append(
                dict(
                    source=keys[0],
                    choice=keys[1],
                    mode=keys[2],
                    scope=scope,
                    n=len(f),
                    median=f.equity.median(),
                    quartile=f.equity.quantile(0.25),
                    worst=f.equity.min(),
                    superior=int((f.equity > reference.equity + 1e-10).sum()),
                    dd=f.dd.median(),
                    win=f.win.median(),
                    later=f.later.median(),
                    r26=f.r26.median(),
                    parent=f.parent.iloc[0],
                    positive=(f.equity > 1.0 + 1e-10).mean(),
                    changed=(np.abs(f.equity - f.parent) > 1e-10).sum(),
                )
            )
    return pd.DataFrame(rows)


def inspect(a, source, stage, b, s):
    own = ROOT / stage / source
    params = read_best(stage, source)
    replay.persist(own, "parameters", params)
    buy, sell = summarize.parameters(params, b, s)
    bars = stress.bar_panel()
    quotes = np.load(auction_data.CACHE / "shares.npy", mmap_mode="r")
    tapes = {m: inside.tape(a, m) for m in dict.fromkeys((*CORE, source))}
    rows = defaultdict(list)
    neighbors_all = []
    navs = {}
    for i, tag in enumerate(params.choice):
        label = f"{source}_{tag}"
        registry = {}
        for target, x in tapes.items():
            values, h, seg, summary, near = by_target(
                source, tag, x, buy[i], sell[i], own
            )
            if target == source:
                require(
                    np.allclose(
                        values,
                        params.loc[i, list(kernel.FIELDS)].to_numpy(float),
                        rtol=0,
                        atol=1e-9,
                    ),
                    "全网格结果偏离独立账户",
                )
            rows["periods"].extend(seg)
            rows["transfer"].append(summary)
            neighbors_all.append(near)
            navs[f"{tag}_{target}"] = h.nav.to_numpy()
            registry[target] = h.nav.to_numpy()
            rows["restarts"].extend(stress.restarts(x, buy[i], sell[i], label))
            if target in (source, "online"):
                rows["execution"].extend(
                    stress.exercise(x, buy[i], sell[i], bars, label)
                )
                rows["capacity"].extend(
                    capacity.panel(x, buy[i], sell[i], quotes, label=label)
                )
        rows["bootstrap"].extend(
            dict(source=source, choice=tag, **r)
            for r in stress.compare_nav(registry, h.day.to_numpy())
        )
        print(stage, source, tag, round(registry[source][-1], 5), flush=True)
    paths = pd.DataFrame(dict(day=h.day, **navs))
    replay.persist(own, "paths", paths)
    for key, records in rows.items():
        replay.persist(own, key, pd.DataFrame(records))
    n = pd.concat(neighbors_all, ignore_index=True)
    replay.persist(own, "neighbors", n)
    replay.persist(own, "local", local_stats(n))


def combine(stage, modes):
    root = ROOT / stage
    for file in (
        "parameters",
        "periods",
        "transfer",
        "restarts",
        "execution",
        "capacity",
        "local",
        "neighbors",
        "bootstrap",
    ):
        material = []
        for mode in modes:
            d = pd.read_csv(root / mode / (file + ".csv"))
            d["source"] = mode
            if "choice" not in d:
                d["choice"] = d.label.str.slice(len(mode) + 1)
            material.append(d)
        replay.persist(root, file, pd.concat(material, ignore_index=True))
    d = pd.read_csv(root / "transfer.csv")
    print(
        d.loc[
            d.source == d["mode"],
            [
                "source",
                "choice",
                "equity",
                "dd",
                "n",
                "win",
                "train",
                "r25",
                "r26",
                "later",
                "limited_equity",
            ],
        ]
        .round(4)
        .to_string(index=False),
        flush=True,
    )
    if all(mode in modes for mode in CORE):
        paired = []
        trajectories = {
            m: pd.read_csv(root / m / "paths.csv", dtype={"day": str}) for m in CORE
        }
        days = trajectories["online"].day
        require(all(q.day.equals(days) for q in trajectories.values()), "日期不一致")
        for choice in search.NAMES:
            if not all(f"{choice}_{m}" in trajectories[m] for m in CORE):
                continue
            bank = {m: trajectories[m][f"{choice}_{m}"].to_numpy() for m in CORE}
            paired.extend(
                dict(choice=choice, **r)
                for r in stress.compare_nav(bank, days.to_numpy())
            )
        replay.persist(root, "paired_tuned", pd.DataFrame(paired))


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("stage", choices=("grid", "cross"))
    cli.add_argument("--modes", choices=halt.ACTIVE, nargs="+", default=CORE)
    cli.add_argument("--collect", action="store_true")
    opt = cli.parse_args()
    check()
    if not opt.collect:
        a = events.assets()
        events.with_book(a, "base")
        b, s = design.grid("strategy")
        for mode in opt.modes:
            inspect(a, mode, opt.stage, b, s)
    combine(opt.stage, opt.modes)


if __name__ == "__main__":
    main()
