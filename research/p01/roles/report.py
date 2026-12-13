"""联动账户、逐项拆分、同一笔买入换卖点、所有联动对照的统计。绝对比率在报表统一为百分数。"""

from __future__ import annotations

from itertools import product
import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import (
    END,
    POOLS,
    PERIODS,
    COST,
    panel,
    save,
    window,
    read,
    digest,
)
from . import policy, portfolio, study, integrity, group
from .capture import DEST

TOP = (0, 25, 19)
OFFICIAL = (0, 0, 0)
ACCOUNTS = DEST / "accounts"
FOCUS = [
    (0, 25, s)
    for s in (
        0,
        1,
        2,
        3,
        6,
        7,
        8,
        10,
        14,
        15,
        16,
        17,
        18,
        19,
        20,
        21,
        22,
        23,
        24,
        31,
        36,
        39,
        44,
    )
] + [
    (1, 25, 19),
    (2, 25, 19),
    (3, 25, 19),
    (12, 25, 19),
    (12, 25, 24),
    (0, 6, 19),
    (0, 6, 39),
    (0, 8, 8),
    (0, 8, 19),
    (9, 0, 19),
    (9, 8, 0),
    (9, 8, 39),
    (0, 25, 47),
    (0, 25, 38),
    (0, 8, 39),
    (0, 25, 13),
    (1, 0, 0),
    (2, 0, 0),
    (8, 0, 0),
]
OTHER = {
    "no_concept": [
        (12, 25, 19),
        (12, 25, 24),
        (1, 25, 19),
        (2, 25, 19),
        (8, 0, 0),
        (0, 25, 19),
        (0, 25, 39),
    ],
    "market": [
        (11, 7, 21),
        (4, 6, 39),
        (4, 26, 39),
        (0, 25, 19),
        (0, 25, 39),
        (0, 25, 0),
    ],
}


def tag(mode, source, spec):
    return f"{mode}-{source}-" + "-".join(map(str, spec))


def describe(mode, source, spec):
    return dict(
        case=tag(mode, source, spec),
        mode=mode,
        source=source,
        pool=spec[0],
        buy=spec[1],
        sell=spec[2],
        title=portfolio.describe(spec),
    )


def specs_for(mode, locked):
    trials = [OFFICIAL]
    if mode == "standard":
        trials += [tuple(v["spec"]) for v in locked.values()]
        trials += [
            (i, j, k)
            for i, j, k in product(
                range(len(policy.POOLS)),
                range(len(policy.BUYS)),
                range(len(policy.SELLS)),
            )
            if (i != 0) + (j != 0) + (k != 0) == 1
        ]
        trials += FOCUS
    else:
        trials += OTHER[mode]
    trials += [policy.independent(*s) for s in trials]
    return list(dict.fromkeys(trials))


def matched_sells(x, base, base_spec, alternatives):
    """相同买入、替换离场。虚拟持仓可重叠，因此只给出配对单笔统计，不能复利。"""
    p = x.p
    details = []
    for sold in base.orders[base.orders.exit != ""].itertuples():
        e, j, t, k = p.pos[sold.entry], sold.j, p.pos[sold.signal], sold.candidate
        for a in alternatives:
            d = x.cue[k, e - t - 1, a]
            b = d + 1
            while b < len(p.days) and not p.sell[b, j] and not p.delisted[b, j]:
                b += 1
            if b >= len(p.days):
                continue
            alt_net = (
                0.0 if p.delisted[b, j] else p.aopen[b, j] / p.aopen[e, j] * (1 - COST)
            ) - 1.0
            orig_exit = p.pos[sold.exit]
            details.append(
                dict(
                    source=x.source,
                    base=tag(x.mode, x.source, base_spec),
                    buy=base_spec[1],
                    original=base_spec[2],
                    sell=a,
                    title=policy.SELLS[a],
                    code=sold.code,
                    entry=sold.entry,
                    initial=sold.exit,
                    exit=p.days[b],
                    delta_day=b - orig_exit,
                    orig_net=sold.net * 100,
                    net=alt_net * 100,
                    diff=100 * (alt_net - sold.net),
                    decision=p.days[d],
                    wave=sold.wave,
                    group_date=sold.group_date,
                    flag=portfolio.observed(x, k, d - t),
                    changed=b != orig_exit,
                )
            )
    return details


def pairs_table(data):
    rows = []
    for key, df in data.groupby(["source", "buy", "original", "sell", "title"]):
        m = df[df.changed]
        rows.append(
            dict(
                zip(("source", "buy", "original", "sell", "title"), key),
                n=len(df),
                changed=len(m),
                earlier=(df.delta_day < 0).sum(),
                later=(df.delta_day > 0).sum(),
                better=(m["diff"] > 1e-9).sum(),
                worse=(m["diff"] < -1e-9).sum(),
                all_mean=df["diff"].mean(),
                on_change=m["diff"].mean(),
                median=m["diff"].median(),
                positive=(df.net > 1e-9).sum(),
                previous=(df.orig_net > 1e-9).sum(),
            )
        )
    return pd.DataFrame(rows)


def changes(q, ref):
    def pairs(df):
        return {(r.entry, r.code): r.exit for r in df.itertuples() if r.entry}

    live, base = map(pairs, (q.orders, ref.orders))
    shared = live.keys() & base.keys()
    new = [v for v in live if v not in base]
    old = [v for v in base if v not in live]
    return dict(
        same_entry=len(shared),
        new_entries=len(new),
        missing_entries=len(old),
        exit_changed=sum(live[k] != base[k] for k in shared),
        sold_extra=int(q.orders.action.isin([4, 5]).sum()),
    )


def value(q, name, stage, cost=COST):
    row = q.metrics(name, cost=cost)
    net = q.orders[q.orders.exit != ""].net.astype(float).clip(lower=0).nlargest(3)
    row.update(
        slice=stage, drop3=100 * ((1 + row["total"] / 100) / np.prod(1 + net) - 1)
    )
    return row


def materialize(x, locked, output, pairs):
    p = x.p
    specs = specs_for(x.mode, locked)
    books = {s: portfolio.single(x, s, *window(p)) for s in specs}
    raw = study.grid(x.mode, x.source).set_index(list(study.SPECS))
    chosen = {tuple(v["spec"]) for v in locked.values()}
    max_error = 0.0
    for spec, q in books.items():
        meta = describe(x.mode, x.source, spec)
        name = meta["case"]
        indexer = raw.loc[spec]
        mx = integrity.audit_ledger(x, spec, q)
        max_error = max(max_error, mx)
        full = value(q, name, "full")
        full.update(changes(q, books[OFFICIAL]))
        full.update(
            {
                "paired_" + k: v
                for k, v in changes(q, books[policy.independent(*spec)]).items()
            }
        )
        if (
            abs(full["total"] - 100 * indexer.full_total) > 1e-8
            or abs(full["dd"] - 100 * indexer.full_dd) > 1e-8
            or abs(full["drop3"] - 100 * indexer.full_drop3) > 1e-7
            or full["closed"] != indexer.full_closed
        ):
            raise ValueError("单账户和网格不符 " + name)
        rows = [full] + [v for v in q.sliced(name) if v["slice"] != "full"]
        q.save(ACCOUNTS / name)
        for phase in ("train", "screen", "review", "short"):
            a, b = window(p, *PERIODS[phase])
            piece = portfolio.single(x, spec, a, b)
            row = value(piece, name, "reset-" + phase)
            if abs(row["total"] - 100 * indexer[phase + "_total"]) > 1e-8:
                raise ValueError("空仓重启不一致 " + name)
            rows.append(row)
            if phase in ("review", "short") and (
                spec in chosen or spec in (TOP, OFFICIAL, (0, 25, 0), (0, 25, 39))
            ):
                piece.save(ACCOUNTS / name / phase)
        for label, cost in (("free", 0.0), ("double", COST + 0.003)):
            alt = portfolio.single(x, spec, *window(p), cost=cost)
            rows.append(value(alt, name, label, cost))
        output.extend([{**r, **meta} for r in rows])
    if x.mode == "standard":
        for spec in (OFFICIAL, (0, 25, 0), (0, 25, 39)):
            pairs.extend(matched_sells(x, books[spec], spec, range(len(policy.SELLS))))
    return dict(mode=x.mode, source=x.source, accounts=len(specs), maxerror=max_error)


def axes(df):
    keep = (df[["pool", "buy", "sell"]] != 0).sum(axis=1) <= 1
    z = df[keep].copy()
    z["title"] = [portfolio.describe(r) for r in z[list(study.SPECS)].to_numpy()]
    rel = [
        "total",
        "dd",
        "win",
        "closed",
        "wins",
        "drop3",
        "exposure",
        "role_exits",
        "missed",
    ]
    cols = ["pool", "buy", "sell", "title"] + [
        f"{s}_{v}"
        for s in ("full", "review", "train", "screen", "stress", "short")
        for v in rel
    ]
    for k in cols:
        if k.rsplit("_", 1)[-1] in ("total", "dd", "win", "drop3", "exposure"):
            z[k] *= 100
    return z[cols].copy()


def tables():
    rows = []
    one = []
    allfiles = read(DEST / "grid.json")
    if any(digest(DEST / u["file"]) != u["sha256"] for u in allfiles["files"]):
        raise ValueError("网格损坏")
    for mode in integrity.MODES:
        per = []
        for lag, age in group.WINDOWS:
            for pool in POOLS:
                z = study.grid(mode, pool, lag, age)
                per.append(z)
                one.append(axes(z).assign(mode=mode, source=pool, lag=lag, age=age))
                ctr = z.iloc[z.control].reset_index(drop=True)
                same = (z.full_total - ctr.full_total).abs() < 1e-10
                for k in ("pool", "buy", "sell", "joint", "role"):
                    ok = (
                        (z.role if k == "role" else z.kind == k)
                        & (z.full_closed >= 70)
                        & (ctr.full_closed >= 70)
                    )
                    candidates = ok & ~same
                    high = z.full_total > ctr.full_total + 1e-10
                    both = (
                        high
                        & (z.full_dd < ctr.full_dd - 1e-10)
                        & (z.full_win > ctr.full_win + 1e-10)
                    )
                    rows.append(
                        dict(
                            mode=mode,
                            source=pool,
                            lag=lag,
                            age=age,
                            kind=k,
                            n=ok.sum(),
                            changed=candidates.sum(),
                            higher=(candidates & high).sum(),
                            three=(both & candidates).sum(),
                            repeat=(
                                both
                                & candidates
                                & (z.review_total > ctr.review_total + 1e-10)
                            ).sum(),
                            median_gain_pp=100
                            * (z.full_total - ctr.full_total)[candidates].median(),
                        )
                    )
        # 描述性边界。每一行都是同一组参数在两库五窗下的较差值和中位数。
        stats = per[0][[*study.SPECS, "kind", "role", "control"]].copy()
        for key in (
            "full_total",
            "full_win",
            "full_dd",
            "full_drop3",
            "full_closed",
            "review_total",
            "screen_total",
            "train_total",
            "stress_total",
        ):
            v = np.array([r[key] for r in per])
            scale = 1 if key == "full_closed" else 100
            worse = np.max if key == "full_dd" else np.min
            stats["both_" + key] = scale * worse(v[:2], axis=0)
            stats["median_" + key] = scale * np.median(v, axis=0)
            stats["worst_" + key] = scale * worse(v, axis=0)
        stats["title"] = [
            portfolio.describe(r) for r in stats[list(study.SPECS)].to_numpy()
        ]
        stats["n_positive"] = np.sum([v.full_total > 0 for v in per], axis=0)
        stats["n_better"] = np.sum(
            [v.full_total > v.full_total.to_numpy()[v.control] + 1e-10 for v in per],
            axis=0,
        )
        stats.to_csv(
            DEST / f"all_{mode}.csv",
            index=False,
            encoding="utf-8-sig",
            float_format="%.6f",
        )
    pd.concat(one, ignore_index=True).to_csv(
        DEST / "axes.csv", index=False, encoding="utf-8-sig"
    )
    pd.DataFrame(rows).to_csv(DEST / "contrasts.csv", index=False, encoding="utf-8-sig")


def main():
    locked = study.check_lock()
    tables()
    audit = []
    pairs = []
    outputs = []
    p = panel(END)
    a = portfolio.make_inputs(p, END)
    for source in POOLS:
        r = group.registry(p, source)
        for mode in integrity.MODES:
            x = portfolio.setup(p, a, r, mode)
            audit.append(materialize(x, locked, outputs, pairs))
            print(audit[-1], flush=True)
    df = pd.DataFrame(outputs)
    df.to_csv(DEST / "accounts.csv", index=False, encoding="utf-8-sig")
    long = pd.DataFrame(pairs)
    long.to_parquet(DEST / "same_entry.parquet", index=False)
    pairs_table(long).to_csv(DEST / "same_entry.csv", index=False, encoding="utf-8-sig")
    save(
        DEST / "checks.json",
        dict(ledgers=audit, rows=len(outputs), pair_cases=len(pairs)),
    )


if __name__ == "__main__":
    main()
