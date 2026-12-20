"""新增的两级门、较严格质量门、受阻接单和反例也按同一口径复跑，不能直接沿用旧账户结果。"""

from __future__ import annotations

from collections import defaultdict
from time import monotonic

import numpy as np
import pandas as pd

from research.exit_v4_20261220 import local

from . import (
    batch,
    blocked,
    confirm,
    evidence,
    integrity,
    ledger,
    oracle,
    prices,
    storage,
    stress,
    tiers,
)
from . import engine as e
from . import rules as r


def candidates():
    return {
        **confirm.models(),
        **{
            "level_" + str(i): tiers.setting("KK4", i) for i in range(len(tiers.ORDERS))
        },
    }


def focus():
    plans = confirm.models()
    return {k: plans[k] for k in confirm.KEYS}


def source(data, frame):
    _, q, _ = local.sample()
    d = frame[
        "day symbol ref open high low close upper floor st".split()
    ].drop_duplicates()
    assert not d.duplicated(["day", "symbol"]).any()
    book = storage.get("prices", "supplement")
    extra = d.merge(
        book[["day", "symbol"]], on=["day", "symbol"], how="left", indicator=True
    )
    missing = extra[extra._merge == "left_only"]
    if not len(missing):
        return book
    auction, raw = local.quotescan(np.array([]), q.iloc[:0], missing)
    known = prices.source.load()["auction"]
    assert all(x in known for x in auction)
    pieces = prices.coverage(raw, data)
    return pd.concat([book, pieces], ignore_index=True)


def check_mix(data, sub):
    models = candidates()
    z = tiers.measured(
        data.t,
        data.feed[1:],
        *batch.encode(list(models.values())),
        data.lo(),
        0,
        0,
        e.faults(data.t),
    )
    table = pd.DataFrame(z, columns=tiers.COLUMNS, index=models)
    full = batch.frame(data, models)
    np.testing.assert_allclose(full, table[e.FIELDS], atol=1e-9)
    for key in models:
        frames = sub[key]
        trig = frames["triggers"]
        x = trig[(trig.wallet == 0) & (trig.why == "replace")]
        shares = x.groupby(["signal", "day"]).fraction.sum()
        first = x.groupby(["signal", "day"]).part.min()
        mark = frames["marks"]
        sold = mark[mark.release > 0].groupby(["signal", "wallet"]).size()
        # 两次同价卖出只算一个卖出日。保护若同晚触发另一份，要按总决策比例检查。
        regular = trig[trig.wallet == 0].groupby(["signal", "day"]).fraction.sum()
        partial = sum(
            regular.loc[ix] < 1 - 1e-10 and first.loc[ix] == 0 for ix in shares.index
        )
        assert (np.isclose(shares, 1.0)).sum() == table.at[key, "whole"], key
        assert partial == table.at[key, "piece"], key
        assert (sold > 1).sum() == table.at[key, "split"], key
    return table.rename_axis("tag").reset_index()


def tests(data, raw):
    plans = confirm.models()
    others = blocked.reduced()
    result = []
    cut = []
    for k in confirm.KEYS:
        p = plans[k]
        for mode in ("matched", "joint_late"):
            cut.append(dict(tag=k, mode=mode, **integrity.prefix(data, p, mode)))
        for name, mode, ev in stress.events(data):
            if name not in (
                "swap_miss",
                "every_sell",
                "half_joint",
                "fill_50",
                "headlines",
                "first_slice",
                "residue",
            ):
                continue
            result.append(
                dict(
                    tag=k, mode=name, **oracle.verify(data, p, raw, mode=mode, shock=ev)
                )
            )
    # 分卖失败的补救必须受当天确认和前晚现金限制。
    for k, p in others.items():
        for mode in ("matched", "joint_late"):
            result.append(
                dict(
                    tag=k,
                    mode="delay_" + mode,
                    **oracle.verify(data, p, raw, mode=mode),
                )
            )
        if k.startswith("H10") or k.startswith("H0"):
            z = e.faults(data.t)
            z[data.lo(20230828), 1] = -1
            result.append(
                dict(tag=k, mode="miss_example", **oracle.verify(data, p, raw, shock=z))
            )
    return pd.DataFrame(cut), pd.DataFrame(result)


def run(data, raw):
    start = monotonic()
    plans = candidates()
    ids = focus()
    rows = defaultdict(list)
    reports = []
    paints = []
    check = []
    annual = []
    original = {}
    for k, p in plans.items():
        for mode in ("matched", "joint_late") if k in ids else ("matched",):
            s, g, b = ledger.details(data, p, raw, mode=mode)
            check.append(
                dict(tag=k, mode=mode, **oracle.verify(data, p, raw, mode=mode))
            )
            if mode == "matched":
                original[k] = b
                annual.extend(ledger.annual(k, g))
            reports.append(dict(tag=k, mode=mode, **evidence.activity(g, b)))
            if k in ids or k in confirm.DYNAMIC:
                paints.append(
                    dict(tag=k, mode=mode, **ledger.intraday(data, raw, g, b))
                )
                for part, v in dict(
                    **b,
                    switches=evidence.swaps(data, g, b),
                    age_profile=evidence.by_age(b),
                ).items():
                    if len(v):
                        rows[part].append(v.assign(tag=k, mode=mode))
    verify = check_mix(data, original)
    print("追加逐笔", len(annual), round(monotonic() - start, 2), flush=True)
    prefix, tests_ = tests(data, raw)
    print("追加核账", len(tests_), round(monotonic() - start, 2), flush=True)
    detail = {k: pd.concat(v, ignore_index=True) for k, v in rows.items()}
    proof = source(data, detail["orders"])
    policy = pd.DataFrame([row for k, p in plans.items() for row in r.encode(k, p)])
    assert r.decode(policy) == plans
    return dict(
        **detail,
        policy=policy,
        independent=pd.DataFrame(check),
        activity=pd.DataFrame(reports),
        measured=verify,
        intraday=pd.DataFrame(paints),
        source=proof,
        prefix=prefix,
        tests=tests_,
        annual=pd.DataFrame(annual),
        scenarios=stress.run_modes(data, plans),
        single=pd.concat(
            [stress.single(data, p, k) for k, p in ids.items()], ignore_index=True
        ),
        common=cluster_common(data, ids),
        omit=stress.omit(data, ids),
    )


def cluster_common(data, plans):
    from .effects import common

    return common(data, plans)
