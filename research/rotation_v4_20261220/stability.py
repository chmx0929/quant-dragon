"""新策略被扰动、原对照固定的对比。另在收紧开盘估价后再次核算七项差异与漏单路径。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

from . import (
    auctionproof,
    bridge,
    credible,
    examples,
    inputs,
    ledger,
    neighbors,
    oracle,
    publication,
    storage,
)
from . import engine as e
from . import rules as r


def fixed(data, strict, plans):
    q, _, _ = neighbors.perturbations()
    snap = storage.get("neighbors", "jitter")
    np.testing.assert_array_equal(q, snap.values)
    source = storage.get("neighbors", "intervals").query('against=="level"')
    results = []
    for label, sample, mode in [
        ("main", data, "matched"),
        ("strict", strict, "matched"),
        ("strict_late", strict, "joint_late"),
    ]:
        controls = {
            k: e.run(sample, plans[k], mode=mode)[0]
            for k in (*publication.CORE[:6], "L35_hold", "H10")
        }
        for key in (
            "H10",
            "T30",
            "U80",
            "C25",
            "L30",
            "L35",
            "L35_part",
            "L35_U",
            "L35_hold",
        ):
            p = plans[key]
            left, right, cash, idx = r.book(data.t, p)
            base = np.stack([left[0], right[0]])
            for axis in ("times", "quotes", "scores", "all"):
                jitter = q * np.array(
                    [int(s == axis or axis == "all") for k, s, n, d in neighbors.AXES],
                    np.int32,
                )
                ms = neighbors.alternatives(base, jitter)
                x = neighbors.kernel(
                    sample.t,
                    sample.feed[1:],
                    cash,
                    idx,
                    ms,
                    data.lo(),
                    *e.mode_arg(mode),
                    e.faults(data.t),
                )
                old = source[
                    (source.source == label)
                    & (source.tag == key)
                    & (source.group == axis)
                ].set_index("metric")
                new = pd.DataFrame(neighbors.distribution(x, None)).set_index("metric")
                np.testing.assert_allclose(
                    new, old.loc[new.index, new.columns], atol=1e-9
                )
                for control, s in controls.items():
                    if key == control:
                        continue
                    raw = s.to_numpy(float)
                    favorable = x > raw + 1e-10
                    favorable[:, 1] = x[:, 1] < raw[1] - 1e-10
                    ok = favorable[:, [0, 1, 2, 4]]
                    results.append(
                        dict(
                            source=label,
                            tag=key,
                            group=axis,
                            against=control,
                            n=len(x),
                            gain=ok[:, 0].mean(),
                            safer=ok[:, 1].mean(),
                            win=ok[:, 2].mean(),
                            sharpe=ok[:, 3].mean(),
                            three=(ok.sum(1) >= 3).mean(),
                            all=ok.all(1).mean(),
                            gain_safer=(ok[:, 0] & ok[:, 1]).mean(),
                        )
                    )
        print("固定对照", label, flush=True)
    return pd.DataFrame(results)


def examples_l35(src, raw, plans):
    records = defaultdict(list)
    overview = []
    for k in ("L35", "KK4"):
        p = plans[k]
        for label, day, fault, d1, d2 in [
            ("sell", 20230828, 1, 20230821, 20231130),
            ("buy", 20230829, 0, 20230821, 20231130),
            ("oct", 20241023, 0, 20241014, 20241129),
            ("feb", 20250218, 3, 20250205, 20250312),
            ("aug", 20250819, 3, 20250811, 20250903),
        ]:
            if k == "KK4" and fault == 3:
                continue
            for omit in [False, True]:
                ev = e.faults(src.t)
                if omit:
                    ev[src.lo(day), fault] = 1 if fault == 3 else -1
                stats, g, tables = ledger.details(src, p, raw, shock=ev)
                proof = oracle.verify(src, p, raw, shock=ev)
                when = g.dd.idxmax()
                peak = g.nav.loc[:when].idxmax()
                keys = dict(tag=k, trial=label, lost=omit)
                overview.append(
                    dict(
                        **keys,
                        date=day,
                        peak=peak,
                        trough=when,
                        delta=proof["delta"],
                        **stats.to_dict(),
                    )
                )
                for name in ("orders", "deals", "plans", "triggers", "nav"):
                    f = tables[name]
                    days = f.buy if name == "deals" else f.day
                    ok = days.between(d1, d2)
                    if ok.any():
                        records[name].append(examples.named(f[ok]).assign(**keys))
    return dict(
        totals=pd.DataFrame(overview),
        **{k: pd.concat(v, ignore_index=True) for k, v in records.items()},
    )


def run(data, raw):
    plans = auctionproof.policies(data)
    src = credible.strict(data)
    ref = (
        storage.get("credible", "selected")
        .assign(mode="matched")
        .set_index(["tag", "mode"])
    )
    x, y, z = bridge.bridge(src, inputs.FIRST, None, "matched", ref)
    return dict(
        fixed=fixed(data, src, plans),
        effects=pd.DataFrame(x),
        check=pd.DataFrame(y),
        entries=pd.DataFrame(z),
        **examples_l35(src, raw, plans),
    )
