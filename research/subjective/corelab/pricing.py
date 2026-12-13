"""原价、历史文件版本以及除权事件的独立回溯核验。"""

from __future__ import annotations

import pickle

import numpy as np
import pandas as pd

from . import account, features, sectors
from .census import evidence
from .common import DATA, END, OUT, PRIMARY, digest, load_panel, read, reprice, save
from .verify import one


def factor_from_ref(p):
    """只在有除权因子变动且有参考昨收时，用上次实际收盘/官方参考昨收替代因子比。"""
    alt = np.full_like(p.factor, np.nan)
    latest = np.zeros(p.close.shape[1])
    factor = np.full(len(latest), np.nan)
    scale = np.ones(len(latest))
    diff = []
    n = 0
    for d in range(len(p.days)):
        valid = np.isfinite(p.close[d])
        changed = valid & (latest > 0) & (factor != p.factor[d]) & (p.pre_close[d] > 0)
        delta = latest * factor / p.factor[d] - p.pre_close[d]
        n += int(changed.sum())
        for j in np.flatnonzero(changed & (np.abs(delta) > 0.010001)):
            diff.append(
                dict(
                    date=p.days[d],
                    stock=p.codes[j],
                    prev=latest[j],
                    previous_factor=factor[j],
                    factor=p.factor[d, j],
                    ref=p.pre_close[d, j],
                    delta=delta[j],
                    bps=1e4 * delta[j] / p.pre_close[d, j],
                )
            )
        scale[changed] *= latest[changed] / p.pre_close[d, changed]
        latest[valid] = p.close[d, valid]
        factor[valid] = p.factor[d, valid]
        alt[d, valid] = scale[valid]
    return alt, n, pd.DataFrame(diff)


def vintage(p):
    """用早一周归档的原价缓存核对同一历史交易日。不能据此排除更早的数据商修订。"""
    path = DATA / "backtest/cache/marketx_raw_20220104_20261204.pkl"
    if not path.exists():
        return {"available": False}
    fields = ("open", "high", "low", "close", "pre_close", "amount")
    mismatches = {k: 0 for k in fields}
    missing = extra = observations = 0
    with path.open("rb") as f:
        history = pickle.load(f)
    days = sorted(history)
    if days != [d for d in p.days if "20220104" <= d <= "20261204"]:
        raise ValueError("旧版交易日不全")
    for day in days:
        d = p.pos[day]
        quotes = history.pop(day)
        panel = {p.col[c]: q for c, q in quotes.items() if c in p.col}
        use = np.array(list(panel))
        observations += len(use)
        missing += len(set(np.flatnonzero(np.isfinite(p.open[d]))) - set(panel))
        extra += int((~np.isfinite(p.open[d, use])).sum())
        for key in fields:
            prev = np.array([v[key] for v in panel.values()])
            mismatches[key] += int(
                (
                    ~np.isclose(
                        prev, getattr(p, key)[d, use], rtol=0, atol=1e-8, equal_nan=True
                    )
                ).sum()
            )
    return dict(
        available=True,
        file=path.name,
        sha256=digest(path),
        days=len(days),
        observations=observations,
        old_missing=missing,
        old_extra=extra,
        mismatches=mismatches,
    )


def pricing(threads=8):
    evidence()
    p = load_panel(END)
    ver = vintage(p)
    print("原价跨版本核对", ver, flush=True)
    f, count, outliers = factor_from_ref(p)
    outliers.to_csv(OUT / "factor_checks.csv", index=False, encoding="utf-8-sig")
    paths = read(OUT / "leaders.json")["paths"]
    paths.update(read(OUT / "consistency.json")["paths"])
    paths["wave"] = read(OUT / "wave_leader.json")
    from .waiting import confirmations

    base = pd.concat(
        [
            pd.read_csv(OUT / name, encoding="utf-8-sig")
            for name in ("descriptive.csv", "consistent_stats.csv", "wave_stats.csv")
        ]
    )
    p.factor = f
    reprice(p)
    features.prepare(p)
    z = account.bars(p)
    rows = []
    for source in PRIMARY:
        a = sectors.build_pool(p, source)
        wave = confirmations(p, a[2])[paths["wave"]["rule"]["event"]]
        for label in ("frozen", "balanced", "annual", "friday", "wave"):
            rule = paths[label]["rule"]
            for w in ("long", "review"):
                summary, _, detail = one(
                    rule, p, z, a, w, wave=wave if label == "wave" else None
                )
                src = (
                    (
                        OUT / "winner"
                        if label == "frozen"
                        else OUT / "descriptive" / label
                    )
                    / source
                    / w
                )
                trades = pd.read_csv(
                    src / "trades.csv", encoding="utf-8-sig", dtype={"entry": str}
                )
                old = set(zip(trades.entry, trades.code))
                now = {(p.days[h["entry"]], p.codes[h["stock"]]) for h in detail}
                affected = []
                for r in trades.itertuples():
                    changed = outliers.loc[
                        (outliers.stock == r.code)
                        & (outliers.date > r.entry)
                        & (outliers.date <= str(r.asof))
                    ]
                    affected.extend(changed.stock.tolist())
                ref = base[
                    (base.source == source)
                    & (base.strategy == label)
                    & (base.period == w)
                ].iloc[0]
                rows.append(
                    dict(
                        source=source,
                        strategy=label,
                        period=w,
                        original=ref.total,
                        reference=summary["total"],
                        diff_pp=summary["total"] - ref.total,
                        removed=len(old - now),
                        added=len(now - old),
                        crossed=len(affected),
                        closed=summary["closed"],
                        win=summary["win"],
                        dd=summary["dd"],
                    )
                )
        print(source, "因子复核完成", flush=True)
    pd.DataFrame(rows).to_csv(
        OUT / "factor_summary.csv", index=False, encoding="utf-8-sig"
    )
    save(
        OUT / "pricing.json",
        dict(
            vintage=ver,
            changes=count,
            over_cent=len(outliers),
            max_bps=outliers.bps.abs().max(),
            checks=read(OUT / "prices.json")["checks"],
        ),
    )
