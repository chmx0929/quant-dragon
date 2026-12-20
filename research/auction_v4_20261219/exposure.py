"""风险预算与固定投入对照。所有倍率仅在信号日改变，昨日持仓不因波动变化重配。"""

from __future__ import annotations
import numpy as np
import pandas as pd

from .config import HERE, filehash, STARTS, DIRECT, write, marked
from .guarded import History, BASE, RULE
from .tranches import ledger
from .evaluate import intervals

PLAN_HASH = "f5f1ef2d5bd1d097f7af1e02139838588601cfb65b8396e3275bf32370077a89"
NORMAL = (30, 40, 50, 55, 60, 65, 70, 75, 80, 90, 100)
MAJOR = (
    "fixed50",
    "fixed60",
    "fixed75",
    "fixed100",
    "atr14",
    "target4",
    "market20",
    "mix",
    "mix_cut",
    "mix60",
    "mix75",
)


def scale(v):
    """以减仓后的万分之一为单位四舍六入五取偶，常规档金额刚好是减仓档两倍。"""
    out = np.rint(np.minimum(2.0, np.asarray(v, float)) * 2500.0) / 2500.0
    assert (out > 0).all() and (out <= 2).all()
    return out


def normalized(current, old):
    v = current.to_numpy(float)
    target = np.broadcast_to(np.asarray(old, float), v.shape)
    good = (v > 1e-10) & np.isfinite(v) & (target > 0) & np.isfinite(target)
    return np.clip(np.divide(target, v, where=good, out=np.ones_like(v)), 0.5, 1.5)


def stock(a, sessions):
    p = a.p
    v = a.x.bars
    t = np.flatnonzero((p[:, 0] != 0) & (a.days >= 20110101))
    out = np.full((len(p), 4), np.nan)
    for i in t:
        j, k = v.index[abs(int(p[i, 0]))]
        assert v.sessions[j] == a.days[i]
        if j < sessions - 1:
            continue
        ref, op, hi, lo, cl = v.values[j + 1 - sessions : j + 1, k, :5].T
        if not ((ref > 0) & (op > 0) & (lo > 0) & (hi >= lo) & (cl > 0)).all():
            continue
        r = 100 * (cl / ref - 1)
        gap = 100 * (op / ref - 1)
        true = 100 * (np.maximum(ref, hi) - np.minimum(ref, lo)) / ref
        out[i] = [
            true.mean(),
            r.std(ddof=1),
            np.sqrt(np.mean(np.minimum(0.0, r) ** 2)),
            gap.std(ddof=1),
        ]
    return pd.DataFrame(out, columns=["atr", "std", "down", "gap"]), t


def options(a):
    assert filehash(HERE / "EXPOSURE_PLAN.md") == PLAN_HASH
    m = a.x.frame
    result = {f"fixed{n}": np.full(len(m), n / 50) for n in NORMAL}
    audit = pd.DataFrame({"day": a.days})
    for n in (10, 14, 20, 30):
        z, at = stock(a, n)
        for col in z:
            signal = z.loc[at, col]
            prior = (
                signal.shift().rolling(120, min_periods=40).median().reindex(m.index)
            )
            result[f"{col}{n}"] = normalized(z[col], prior)
            if col == "atr":
                for level in (3, 4, 5):
                    result[f"target{level}_{n}"] = normalized(z[col], level)
            if n == 14 and col == "atr":
                audit["atr14_raw"] = z[col]
                audit["prior_atr"] = prior
    result["target4"] = result.pop("target4_14")
    for n in (10, 20, 30, 60):
        risk = m.sse_1.rolling(n).std()
        hist = risk.shift().rolling(240, min_periods=240).median()
        result[f"market{n}"] = normalized(risk, hist)
        if n == 20:
            audit["sigma"] = risk
            audit["prior_sigma"] = hist
    result["mix"] = np.sqrt(result["atr14"] * result["market20"])
    for name in ("mix", "atr14", "market20", "target4", "std20", "down20", "gap20"):
        k = result[name]
        result[name + "_cut"] = np.minimum(k, 1.0)
        result[name + "60"] = k * 1.2
        result[name + "75"] = k * 1.5
    return {key: scale(v) for key, v in result.items()}, audit


def replay(a, s, rule, k, mode="matched"):
    # 比例决策只传入与交易日等长的向量，持仓期间没有任何加减仓动作。
    original = a.p
    v = original.copy()
    v[:, 5:7] *= k[:, None]
    if not ((v[:, 5] <= 1.0) & (v[:, 6] > 0.0)).all():
        raise ValueError("不允许融资或负仓")
    a.p = v
    try:
        f = a.frame(s, rule, mode)
    finally:
        a.p = original
    return f


def use(f):
    return f.used[f.bought > 0] / f.nav.shift()[f.bought > 0]


def stats(f):
    pos = use(f)
    r = f.nav / f.nav.shift(fill_value=1.0) - 1.0
    inmarket = (f.nav - f.cash) / f.nav
    assert (
        np.min(f.cash) > -1e-10
        and inmarket.max() <= 1.0 + 1e-10
        and pos.max() <= 1.0 + 1e-10
    )
    return dict(
        **marked(f),
        mean_weight=pos.mean(),
        highest=pos.max(),
        invested=inmarket.mean(),
        worst_day=r.min(),
        volatility=r.std() * np.sqrt(242),
        expected_shortfall=r[r <= r.quantile(0.05)].mean(),
    )


def evaluate():
    records, annual, events, signals = [], [], [], []
    for early in (False, True):
        a = History(early)
        k, audit = options(a)
        starts = STARTS[-1:] if early else STARTS[:-1]
        for name in MAJOR:
            audit[name] = k[name]
        signals.append(audit[(a.p[:, 0] != 0) & (a.days >= 20110101)])
        for path, rule in (("v4", BASE), ("mature", RULE)):
            for s in starts:
                b = a.frame(s, rule)
                for name, w in k.items():
                    sub = name in MAJOR
                    for mode in (
                        ("matched", "direct", "open", "miss", "late")
                        if sub
                        else ("matched",)
                    ):
                        f = replay(a, s, rule, w, mode)
                        rec = dict(
                            path=path, start=s, allocation=name, mode=mode, **stats(f)
                        )
                        if mode == "matched":
                            # 预算不改变任何持股、入场、卖出和个股胜负，严格逐日检查。
                            cols = [
                                "held",
                                "order",
                                "bought",
                                "sold",
                                "win",
                                "trigger",
                                "sid",
                                "deferred",
                            ]
                            assert np.array_equal(f[cols], b[cols])
                            np.testing.assert_allclose(
                                f.gain, b.gain, rtol=1e-10, atol=1e-11
                            )
                            weight = use(f).mean() / use(b).mean()
                            # 仅为区分投入与选时。全段均值不参与信号或预算。
                            neutral = replay(
                                a, s, rule, np.full(len(w), min(2.0, weight))
                            )
                            rec.update(
                                constant=weight * 0.5,
                                same_gain=neutral.nav.iloc[-1] - 1,
                                same_dd=neutral.drawdown.max(),
                                timing=f.nav.iloc[-1] / neutral.nav.iloc[-1] - 1,
                            )
                            if s == 20200101 and sub:
                                annual.extend(
                                    dict(path=path, allocation=name, **r)
                                    for r in intervals(f)
                                )
                        if (
                            sub
                            and mode == "matched"
                            and s in (20110101, 20170101, 20200101, DIRECT)
                        ):
                            weights = (0.0, 0.0) if path == "v4" else (0.5, 1.0)
                            from .guarded import maturity

                            live, tx, _, risk = ledger(
                                a.x,
                                a.p,
                                s,
                                weights,
                                mode,
                                minute=s >= 20200101,
                                allow=maturity,
                                scale=w,
                            )
                            cols = [c for c in live if c != "verify"]
                            np.testing.assert_allclose(
                                f[cols], live[cols], rtol=2e-10, atol=2e-10
                            )
                            rec.update(
                                error=np.abs(
                                    f[cols].to_numpy() - live[cols].to_numpy()
                                ).max()
                            )
                            if s >= 20200101:
                                rec.update(
                                    worst_dd=risk["worst_dd"], minute_dd=risk["mark_dd"]
                                )
                            if s == 20200101 and path == "mature":
                                for deal in tx:
                                    events.append(
                                        dict(
                                            allocation=name,
                                            signal=deal["signal"],
                                            code=deal["code"],
                                            weight=deal["committed"],
                                            account=deal["account"],
                                            stock=deal["stock"],
                                        )
                                    )
                        records.append(rec)
    write("risk_features", pd.concat(signals, ignore_index=True))
    write("sizing_daily", events)
    write("sizing_year", annual)
    z = write("sizing", records)
    brief = z[
        (z.path == "mature")
        & (z.start == 20200101)
        & (z["mode"] == "matched")
        & z.allocation.isin(MAJOR)
    ]
    print(
        brief[
            [
                "allocation",
                "gain",
                "dd",
                "mean_weight",
                "timing",
                "same_dd",
                "worst_dd",
                "worst_day",
            ]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    evaluate()
