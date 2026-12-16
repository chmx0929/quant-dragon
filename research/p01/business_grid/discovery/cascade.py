"""联合参数波动下的年度决策。每年最后一个收盘选规则，换年保持原仓卖点。"""

from contextlib import contextmanager
from itertools import product
from time import perf_counter
from unittest.mock import patch
import argparse
import json

import numpy as np
import pandas as pd

from . import bank, blend_grid as bg, exits, gross, manual, recipes, routes
from . import vicinity as v, vic_rank as vr
from .common import table, init, dump, digest
from ..settings import require

WINDOWS = (
    "早期长段",
    "早期短段",
    "早期等权",
    "早期低值",
    "近段",
    "长短等权",
    "长短低值",
    "近期加权",
)
METHODS = ("基准", "最优", "小扰动", "大扰动", "扰动下界", "高分区众数", "独立轴众数")
SORTS = ("首位", "前二", "所有", "正分", "两类同票")
ORIGIN = 2022


def root():
    return gross.DIR / "neighborhood/cascade"


def fit(values):
    selected, near, wide, sd = vr.decide(values)
    out = {}
    for method, item in selected.items():
        out[method] = dict(
            chosen=int(item),
            raw=values[item],
            near=near[item],
            wide=wide[item],
            risk=sd[item],
            grade=(values[item] + near[item] + wide[item]) / 3,
        )
    return out


def clip(score):
    return np.where(score > -1e7, score, -10.0)


def select(until=2025):
    history = []
    start = perf_counter()
    for k in v.AT:
        older = clip(vr.source("past", k, "full").combined.to_numpy())
        shorter = clip(vr.source("past", k, "real2020").combined.to_numpy())
        early = 0.5 * (older + shorter)
        first = [fit(x) for x in (older, shorter, early, np.minimum(older, shorter))]
        for year in range(ORIGIN - 1, until + 1):
            if year < ORIGIN:
                extra = [first[2], first[2], first[3], first[2]]
            else:
                current = clip(
                    vr.source("recent", k, "until" + str(year)).combined.to_numpy()
                )
                extra = [
                    fit(x)
                    for x in (
                        current,
                        (current + early) * 0.5,
                        np.minimum(early, current),
                        0.25 * early + 0.75 * current,
                    )
                ]
            for name, setup in zip(WINDOWS, first + extra, strict=True):
                for how, stats in setup.items():
                    history.append(
                        dict(through=year, expert=k, window=name, method=how, **stats)
                    )
        print("locked", k, len(history), round(perf_counter() - start, 2), flush=True)
    z = pd.DataFrame(history)
    matrix = (
        z[["expert", "chosen"]]
        .drop_duplicates()
        .sort_values(["expert", "chosen"])
        .reset_index(drop=True)
    )
    return z.merge(matrix.reset_index(names="id"), validate="many_to_one"), matrix


def form(a, reference, early=False):
    # 相同量纲的开盘上限合并。策略在前一晚独立生成首选，次日不改用另一组。
    gap = sorted({cap for k in v.AT for cap in v.levels(k)[1]["开盘上限"]})
    tags = manual.Account(a)
    kind = "proxy" if early else "lagged"
    tags.attach("priority", "all", kind, bg.entries("priority", "all", kind))
    picks = np.full((len(reference), a.stop - a.begin), -1, np.int16)
    gates = []
    labels = []
    sales = []
    labels0 = []
    conf = []
    for k in v.AT:
        shape, timing, gate, caps, sale = v.policies(a, k)
        cal = timing.iloc[::81]
        folder = v.path(early)
        info = json.loads((folder / "entries.json").read_bytes())
        path = folder / f"orders_{k}.npy"
        require(info["checksums"][str(k)] == digest(path), "信号输入变化")
        selected = np.load(path)
        for row, expert in reference[reference.expert.eq(k)].iterrows():
            key = int(expert.chosen)
            r = v.rule(key)
            market = len(gates) + r.market
            side = len(sales) + r.sell
            picks[row] = np.where(gate[r.market], selected[r.entry], -1)
            labels0.append(
                dict(
                    name=v.UNITS[k],
                    rule=k,
                    index=key,
                    **shape.iloc[r.entry].to_dict(),
                    **timing.iloc[key % 729].to_dict(),
                    signals=sale.signals.iat[r.sell],
                )
            )
            conf.append(
                dict(
                    kind="fine",
                    mode=v.PRIMARY[k],
                    setup=v.UNITS[k],
                    template=int(k),
                    entry=row,
                    market=market,
                    cap=gap.index(caps[r.cap]),
                    sell=side,
                )
            )
        gates.extend(gate)
        labels.extend([f"情绪{t.情绪}涨停{t.涨停}" for t in cal.itertuples()])
        sales.extend(sale.to_dict("records"))
    require(
        reference.equals(
            reference.sort_values(["expert", "chosen"]).reset_index(drop=True)
        ),
        "定参顺序变化",
    )
    quality = pd.DataFrame(conf)
    require(
        np.array_equal(quality.entry, np.arange(len(reference))), "组合定义没有对齐"
    )
    rows = pd.DataFrame(sales)
    tags.sells = list(rows.itertuples(index=False))
    tags.labels = labels
    tags.series = picks
    tags.gates = np.asarray(gates)
    return tags, picks, quality, rows, gap, pd.DataFrame(labels0)


@contextmanager
def book(a, reference, early=False):
    ac, picks, quality, rows, gap, details = form(a, reference, early)
    with (
        patch.object(recipes, "GAPS", gap),
        patch.object(exits, "grid", lambda: rows),
        patch.object(bank, "load_candidates", lambda *args, **kwargs: (ac, picks)),
    ):
        b = bank.create(a, quality, early)
        yield b, details


def choices(b, ranking):
    configurations = []
    lane = []
    records = []
    daymap = np.array([int(d[:4]) for d in b.dates])
    years = np.unique(daymap)
    periods = [
        (
            0 if i == 0 else np.searchsorted(daymap, yr) - 1,
            np.searchsorted(daymap, yr + 1) - 1 if i + 1 < len(years) else len(b.dates),
        )
        for i, yr in enumerate(years)
    ]
    groups = {
        (d, w, m): part.sort_values(["grade", "expert"], ascending=[False, True])
        for (d, w, m), part in ranking.groupby(["through", "window", "method"])
    }
    for window, method in product(WINDOWS, METHODS):
        for strat in [*v.AT, *SORTS]:
            schedule = np.full(len(b.dates), -1, np.int16)
            cid = len(configurations)
            for (start, stop), yr in zip(periods, years, strict=True):
                q = groups[yr - 1, window, method]
                require((q.through < yr).all() and len(q) == 4, "使用已知年度之后数据")
                chosen = q
                if isinstance(strat, int):
                    chosen = q[q.expert.eq(strat)]
                elif strat == "首位":
                    chosen = q.head(1)
                elif strat == "前二":
                    chosen = q.head(2)
                elif strat == "正分":
                    chosen = q[q.grade > 0]
                ix = chosen.id.to_numpy(int)
                part = np.full(stop - start, -1, np.int16)
                for i in ix[::-1]:
                    signal = b.picks[i, start:stop]
                    active = signal >= 0
                    if strat == "两类同票":
                        active &= (b.picks[ix, start:stop] == signal).sum(axis=0) >= 2
                    part[active] = i
                schedule[start:stop] = part
                records.append(
                    dict(
                        config=cid,
                        year=yr,
                        train=yr - 1,
                        first=b.dates[start],
                        last=b.dates[stop - 1],
                        members=" ".join(map(str, ix)),
                        group=" ".join(map(str, chosen.expert)),
                    )
                )
            configurations.append(
                dict(window=window, method=method, priority=str(strat))
            )
            lane.append(schedule)
    return pd.DataFrame(configurations), np.stack(lane), pd.DataFrame(records)


def replay(b, decisions, folder):
    begin = perf_counter()
    cfg, seq, roster = choices(b, decisions)
    table(folder / "plan.csv", roster)
    table(folder / "configs.csv", cfg)
    np.save(folder / "choices.npy", seq)
    checks = []
    detail = []
    for year in range(ORIGIN, 2027):
        first = 0 if year == ORIGIN else b.stamp(str(year) + "0101") - 1
        stats = bank.summarize(bank.evaluate(b, seq, start=first))
        detail.append(
            pd.concat([cfg.reset_index(names="config"), stats], axis=1).assign(
                begin=year
            )
        )
        for i in range(len(seq)):
            h, o = b.recheck(seq[i], first, miss=True)
            q = gross.measure(h, o)
            require(
                np.allclose(
                    [q[v0] for v0 in bank.DAILY],
                    stats.loc[i, bank.DAILY].to_numpy(),
                    rtol=1.0e-10,
                    atol=1.0e-10,
                ),
                "账户逐笔复核有误",
            )
            checks.append((year, i, len(o)))
        print(
            "calculation",
            year,
            len(checks),
            round(perf_counter() - begin, 1),
            flush=True,
        )
    summary = pd.concat(detail, ignore_index=True)
    table(folder / "summary.csv", summary)
    # 不把后段精度用于修订前段整年选择。每年末根据当时完整历史挑选下一期的配置。
    report = routes.ranked(b, seq, cfg, folder / "scheduled")
    verify = summary[summary.begin.eq(2022)]
    isolated = report[(report.method == "fitted") & report.objective.eq("combined")]
    require(
        np.isclose(verify.combined.max(), isolated.combined.iloc[0], atol=1e-9),
        "组合汇总有误",
    )
    dump(
        folder / "result.json",
        dict(
            total=len(seq),
            runs=len(checks),
            orders=sum(z[2] for z in checks),
            decisions=digest(folder / "choices.npy"),
            performance=digest(folder / "summary.csv"),
            selection=digest(folder / "ranking.csv"),
        ),
    )
    print(
        verify.nlargest(10, "combined")[
            ["window", "method", "priority", "n", "win", "equity", "dd"]
        ]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


def main():
    cmd = argparse.ArgumentParser()
    cmd.add_argument("--reuse", action="store_true")
    opt = cmd.parse_args()
    init()
    folder = root()
    if not opt.reuse:
        decisions, candidates = select()
        table(folder / "ranking.csv", decisions)
        table(folder / "pool.csv", candidates)
    else:
        decisions = pd.read_csv(folder / "ranking.csv", float_precision="round_trip")
        candidates = pd.read_csv(folder / "pool.csv")
    with bg.active("lagged"), book(bg.sources("lagged"), candidates) as (b, details):
        table(folder / "parameters.csv", details)
        replay(b, decisions, folder)


if __name__ == "__main__":
    main()
