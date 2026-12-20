"""第二轮向前选择。每年首日应用上一年末以前的记录，每次独立试算，同一被测账户不断档。"""

from __future__ import annotations
import json
import numpy as np
import pandas as pd
from .revisit import full_book, batch, sequence
from .development import score, js
from .panel import OUT
from .validation import persist
from .families import overheat
from .refine import rule, spec


def price(ratio=0.95, bp=50, a=20, b=60):
    return rule("cheaper", bp, [f"lim_ratio{a}_{b}", ratio, -1])


def heat(n=5, high=12):
    return overheat(n, high, "thin")


def fixed():
    return {
        "V4": {},
        "L50": spec(price()),
        "H12": spec(heat()),
        "L50H": spec(price(), heat()),
        "L30H": spec(price(bp=30), heat()),
        "L50H3": spec(price(), heat(3)),
        "F50": spec(rule("cheaper", 50)),
    }


def years(b):
    return [
        int(k)
        for k in np.unique(b.x.days // 10000)
        if (b.x.days < k * 10000 + 101).sum() >= 700
    ]


def packs(b):
    labels, policies = zip(*sequence(b))
    return np.asarray(labels), list(policies)


def train(b, windows, policies, labels):
    stats, length = batch(b, policies, windows)
    assert np.isfinite(stats).all()
    quality = score(stats, length)
    d = quality - quality[:1, :, :]
    paired = d.mean(axis=2)
    med = np.median(paired, axis=1)
    value = 0.4 * paired.mean(axis=1) + 0.3 * med + 0.3 * d.min(axis=(1, 2))
    # 单点表现与邻近点同样重要。只容许两条估值和所有训练窗口均无退化的设置。
    v = pd.Series(value)
    prev = v.groupby(labels, sort=False).shift(1)
    nxt = v.groupby(labels, sort=False).shift(-1)
    smooth = pd.concat([prev, v, nxt], axis=1).mean(axis=1)
    adj = 0.5 * value + 0.5 * smooth.to_numpy()
    good = (d.min(axis=(1, 2)) >= -1e-10) & (smooth.to_numpy() > 0) & (value > 0)
    return adj, good, d


def menu():
    return {
        "price": [price(), price(0.9), price(1.0), price(0.95, 25), price(0.95, 40)],
        "heat": [heat(), heat(3), heat(7), heat(5, 10), heat(5, 14)],
    }


def choose(d, by_name):
    active = []
    i = 1
    for label, values in by_name.items():
        neighborhood = d[i : i + len(values)]
        if np.min(d[i]) >= -1e-10 and np.min(np.median(neighborhood, axis=0)) > 0:
            active.append(values[0])
        i += len(values)
    return spec(*active) if active else {}


def run_selection():
    b = full_book()
    labels, policies = packs(b)
    targets = years(b)
    # 各年只用截至上一年最后一个交易日的数据，在全段和最近三个完整年各算两套账。
    windows = {}
    for y in targets:
        for span in ("expanding", "three"):
            windows[(y, span)] = (
                20170101 if span == "expanding" else (y - 3) * 10000 + 101,
                (y - 1) * 10000 + 1231,
            )
    st, length = batch(b, policies, windows)
    values = score(st, length)
    diffs = values - values[:1]
    no_reduction = np.array(
        ["cheaper" in js(s) or "slope" in s or '"cap"' in js(s) for s in policies]
    )
    records = []
    for t, y in enumerate(targets):
        end = b.x.days.searchsorted(y * 10000 + 101)
        assert b.x.days[end - 1] < (y * 10000 + 101)
        d = diffs[:, 2 * t : 2 * t + 2, :]
        agg = d.mean(axis=2)
        value = (
            0.4 * agg.mean(axis=1)
            + 0.3 * np.median(agg, axis=1)
            + 0.3 * d.min(axis=(1, 2))
        )
        s = pd.Series(value)
        g = s.groupby(labels, sort=False)
        smooth = pd.concat([g.shift(1), s, g.shift(-1)], axis=1).mean(axis=1).to_numpy()
        adjusted = (smooth + value) / 2
        ok = (d.min(axis=(1, 2)) >= -1e-10) & (value > 0) & (smooth > 0)
        for tag, valid in [("WF_GRID", ok), ("WF_PRICE", ok & no_reduction)]:
            k = (
                int(np.argmax(np.where(valid, adjusted, -np.inf)))
                if np.any(valid)
                else 0
            )
            records.append(
                dict(
                    year=y,
                    through=int(b.x.days[end - 1]),
                    code=tag,
                    i=k,
                    considered=int(valid.sum()),
                    criterion=adjusted[k],
                    policy=js(policies[k]),
                )
            )
        options = menu()
        choices = [{}] + [spec(r) for rules in options.values() for r in rules]
        sample = {k: v for k, v in windows.items() if k[0] == y}
        _, _, q = train(
            b, sample, choices, ["base"] + [k for k, v in options.items() for _ in v]
        )
        step = choose(q, options)
        records.append(
            dict(
                year=y,
                through=int(b.x.days[end - 1]),
                code="WF_PAIR",
                i=-1,
                considered=len(choices),
                criterion=None,
                policy=js(step),
            )
        )
        print(y, [r["policy"] for r in records[-3:]], flush=True)
    persist("rolling_choice", records)


def calendar(b, table=None):
    if table is None:
        table = pd.read_csv(OUT / "rolling_choice.csv")
    plans = {}
    for tag, group in table.groupby("code", sort=False):
        p = b.base.copy()
        for row in group.itertuples():
            mask = b.x.days // 10000 == row.year
            if not mask.any():
                continue
            assert row.through == b.x.days[np.flatnonzero(mask)[0] - 1]
            p[mask] = b.plan(json.loads(row.policy))[mask]
        plans[tag] = p
    return plans


def all_plans(b, walk=True):
    data = {k: b.plan(s) for k, s in fixed().items()}
    if walk and b.x.days[0] >= 20170101:
        data.update(calendar(b))
    return data


if __name__ == "__main__":
    run_selection()
