"""把相互衔接的持仓视为一轮，检查收益和相对优势是否集中在极少数整轮中。"""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
from math import comb

import numpy as np
import pandas as pd

from . import (
    allocation,
    batch,
    boundary,
    credible,
    evidence,
    finalists,
    integrity,
    ledger,
    oracle,
    overlap,
    storage,
    stress,
)
from . import engine as e

EXTRA = {"L35_75": "L35", "L45_U_75": "L45_U"}
BASE = ("v4", "K15W", "KK4", "L35_hold")
REPORT = ("L35", "L35_75", "L45_U", "L45_U_75")


def scenarios(data):
    first, extra = boundary.make(data)
    all_plans = {**first, **extra}
    return {
        **{k: all_plans[k] for k in finalists.KEYS},
        **{k: overlap.budget(all_plans[t], 75) for k, t in EXTRA.items()},
    }


def rounds(sample, result):
    # 先按订单实际结算的日期切分。计划尚未成交不当作跨夜仓位，次日另起一轮。
    daily = pd.DataFrame({k: x[1].nav for k, x in result.items()})
    bought = (
        np.column_stack([x[1].buys.to_numpy() for x in result.values()]).sum(axis=1) > 0
    )
    held = (
        np.column_stack([x[1].held.to_numpy() for x in result.values()]).sum(axis=1) > 0
    )
    start = np.flatnonzero(held & ~np.r_[False, held[:-1]])
    stop = np.flatnonzero(~held & np.r_[False, held[:-1]])
    assert len(start) == len(stop) and np.all(stop > start) and bought[start].all()
    assert not held[-1]
    prev = daily.shift(fill_value=1.0)
    logs = np.log(daily / prev)
    candidates = stress.signals(sample) + 1
    windows = []
    notes = []
    pos = np.zeros(len(daily), bool)
    for j, (a, b) in enumerate(zip(start, stop, strict=True)):
        pos[a : b + 1] = True
        ix = candidates[
            (candidates >= a + sample.lo()) & (candidates <= b + sample.lo())
        ]
        assert len(ix) and ix[0] == sample.lo() + a
        windows.append(ix)
        rec = dict(
            first=daily.index[a],
            last=daily.index[b],
            length=b - a + 1,
            possible=len(ix),
            seq=j + 1,
        )
        value = logs.iloc[a : b + 1].sum()
        np.testing.assert_allclose(
            value, np.log(daily.iloc[b] / prev.iloc[a]), atol=1e-10
        )
        notes.append({**rec, **value.to_dict()})
    assert (
        not np.any(bought & ~pos)
        and np.max(np.abs(logs.loc[~pos].values), initial=0.0) < 1e-10
    )
    table = pd.DataFrame(notes)
    np.testing.assert_allclose(
        table[list(result)].sum(), np.log(daily.iloc[-1]), atol=1e-10
    )
    return table, windows


def actions(windows, depth):
    # 覆盖整个区间中所有可能买入的早晨，哪怕初始路径在该日没有实际委托。
    groups = list(combinations(range(len(windows)), depth))
    assert len(groups) == comb(len(windows), depth)
    span = sum(sorted(map(len, windows), reverse=True)[:depth])
    result = np.full((len(groups), span, 3), -1, dtype=np.int32)
    result[:, :, 1] = 0
    for j, v in enumerate(groups):
        indices = np.concatenate([windows[i] for i in v])
        result[j, : len(indices), 0] = indices
    return result, groups


def verify_failure(sample, p, raw, event, expected):
    reject = e.faults(sample.t)
    for i, c, v in event:
        if i >= 0:
            reject[i, c] = v
    st, g, bs, lots = e.run(sample, p, shock=reject)
    np.testing.assert_allclose(st, expected, atol=1e-9)
    g = ledger.record(g)
    ledger.validate(sample, st, g, bs, lots, ledger.trades(sample, g, lots))
    ix = reject[sample.lo() :, 0] < 0
    assert (g.used.to_numpy()[ix] == 0).all()
    return oracle.verify(sample, p, raw, shock=reject)


def compare(sample, raw, policies, result, label, table, windows, tables):
    records = []
    pairs = []
    proof = []
    for depth in (1, 2, 3):
        events, groups = actions(windows, depth)
        level = {k: batch.shocks(sample, p, events) for k, p in policies.items()}

        def dates(j):
            return " ".join(str(int(table["first"].iloc[i])) for i in groups[j])

        for k, frame in level.items():
            if depth == 1:
                part = table[["first", "last", "seq"]].copy()
                part["original"] = table[k]
                for c in ("gain", "dd", "win", "sharpe", "n"):
                    part[c] = frame[c]
                part["lost"] = np.log1p(result[k][0].gain) - np.log1p(part.gain)
                tables["single"].append(part.assign(source=label, tag=k))
            for b in BASE:
                if k == b:
                    continue
                f = level[b]
                delta = np.log1p(frame.gain) - np.log1p(f.gain)
                least = int(delta.idxmin())
                diff = table[k] - table[b]
                extra = float(diff.sum())
                key = dict(source=label, tag=k, against=b, depth=depth)
                adv = diff.nlargest(depth)
                common = tuple(sorted(map(int, adv.index)))
                g = groups.index(common)
                records.append(
                    dict(
                        **key,
                        n=len(delta),
                        original=extra,
                        ranked_gain=adv.sum(),
                        ranked_dates=dates(g),
                        after_ranked=delta.iloc[g],
                        gain_share=(delta > 1e-10).mean(),
                        wins=(frame.win > f.win + 1e-10).mean(),
                        safer=(frame.dd < f.dd - 1e-10).mean(),
                        sharpe=(frame.sharpe > f.sharpe + 1e-10).mean(),
                        median=delta.median(),
                        worst=delta.iloc[least],
                        worst_dates=dates(least),
                        worst_gain=frame.gain.iloc[least],
                        worst_control=f.gain.iloc[least],
                        max_dd=frame.dd.max(),
                        min_gain=frame.gain.min(),
                    )
                )
                if depth == 1:
                    pairs.append(
                        dict(
                            **key,
                            positive=int((diff > 1e-10).sum()),
                            neutral=int((abs(diff) <= 1e-10).sum()),
                            negative=int((diff < -1e-10).sum()),
                            biggest=diff.max(),
                            smallest=diff.min(),
                            beats=int((delta > 1e-10).sum()),
                            reversal=" ".join(
                                dates(i) for i in np.flatnonzero(delta <= 1e-10)
                            )
                            or "-",
                        )
                    )
                if k in REPORT and b == "KK4":
                    for name in (k, b):
                        ver = verify_failure(
                            sample,
                            policies[name],
                            raw,
                            events[least],
                            level[name].iloc[least],
                        )
                        proof.append(
                            dict(**key, replayed=name, blocked=dates(least), **ver)
                        )
        print("整轮买单中断", label, depth, len(events), flush=True)
    for name, data in (("impact", records), ("pairs", pairs), ("proof", proof)):
        tables[name].append(pd.DataFrame(data))


def run(data, raw):
    controls = storage.get("overlap", "outcomes")
    controls = controls[controls.cap.eq(75)].set_index(["tag", "case"])
    old = finalists.book("annual").query("year==0").set_index(["tag", "source"])
    plans = scenarios(data)
    parts = defaultdict(list)
    for source, sample in (("main", data), ("strict", credible.strict(data))):
        result = {k: e.run(sample, p) for k, p in plans.items()}
        for k, p in plans.items():
            s = result[k][0]
            ref = controls.loc[EXTRA[k], source] if k in EXTRA else old.loc[k, source]
            for f in ("gain", "n", "win", "sharpe", "dd"):
                np.testing.assert_allclose(s[f], ref[f], atol=1e-9)
            if k not in EXTRA:
                continue
            info = dict(tag=k, source=source)
            _, g, d = ledger.details(sample, p, raw)
            pre = integrity.prefix(sample, p, "matched")
            parts["prefix"].append(pd.DataFrame([dict(**info, **pre)]))
            parts["annual"].append(pd.DataFrame(ledger.annual(k, g, source=source)))
            parts["switches"].append(evidence.swaps(sample, g, d).assign(**info))
            for name in ("nav", "orders", "deals"):
                parts[name].append(d[name].assign(**info))
            changes = allocation.switches(sample, p, source, EXTRA[k], 75, k, result[k])
            parts["miss"].append(pd.DataFrame(list(changes)))
            miss, _ = stress.skip_combinations(sample, k, p, 1)
            parts["omit"].append(pd.DataFrame([dict(source=source, **miss)]))
        table, windows = rounds(sample, result)
        parts["blocks"].append(table.assign(source=source))
        compare(sample, raw, plans, result, source, table, windows, parts)
    return {k: pd.concat(v, ignore_index=True) for k, v in parts.items()}
