"""只依赖当前研究截面或单股过去行情的风险预算和参照。正式运行没有引用本模块。"""

from __future__ import annotations
import numpy as np
import pandas as pd

from research.regime_v4_20261219.panel import restore
from .exposure import stock, scale, replay, stats, use, normalized
from .guarded import History, BASE, RULE, maturity
from .tranches import ledger
from .config import HERE, filehash, STARTS, DIRECT, write, table
from .evaluate import intervals

SEAL = "78dd72e23c1e78be885d3b8ba0314bdb23cece6f263715333b52dd4eacd5eac2"
PRIORITY = (
    "plain",
    "local",
    "local_cap",
    "narrow",
    "uncapped",
    "local_mix",
    "local_std",
    "slow",
    "self",
    "relative",
    "local_defense",
)
BROAD = (
    "local",
    "plain",
    "narrow",
    "local_mix",
    "local_cap",
    "uncapped",
    "local_defense",
)


def cross(early):
    p = restore(early)
    rows = []
    a = p.arrays
    for i, d in enumerate(p.days):
        ref, hi, low, op = [
            a[c][i].astype(float) for c in ("ref", "high", "low", "open")
        ]
        ok = (
            p.valid[i]
            & (op > 0)
            & (ref > 0)
            & (hi >= low)
            & (low > 0)
            & np.isfinite(p.f[i, :, 0])
        )
        if ok.sum() < 100:
            rows.append(dict(day=d))
            continue
        spread = (
            100 * (np.maximum(hi[ok], ref[ok]) - np.minimum(low[ok], ref[ok])) / ref[ok]
        )
        rows.append(
            dict(
                day=d,
                typical=np.median(spread),
                q75=np.quantile(spread, 0.75),
                median_return=np.median(p.f[i, ok, 0]),
                average_return=np.mean(p.f[i, ok, 0], dtype=float),
            )
        )
    return rows


def variables(a):
    assert filehash(HERE / "LOCAL_PLAN.md") == SEAL
    f = table("broad")
    f = f[f.day.between(a.days[0], a.days[-1])].reset_index(drop=True)
    np.testing.assert_array_equal(f.day, a.days)
    for n in (5, 7, 10, 12, 14, 16, 18, 20, 25, 30, 40, 60):
        y, t = stock(a, n)
        f[f"atr{n}"] = y.atr
    # 此比较用截至 T-14 的 46 日均值，不含最近十四日。
    f["self"] = (f.atr60 * 60 - f.atr14 * 14) / 46
    f["cross"] = f.typical.rolling(14).mean()
    f["cross75"] = f.q75.rolling(14).mean()
    f["vol"] = f.median_return.rolling(20).std()
    f["avgvol"] = f.average_return.rolling(20).std()
    return f


def plans(a):
    f = variables(a)
    z = np.clip(f.atr14.fillna(4.0).to_numpy() / 4.0, 0.5, 1.5)
    np.testing.assert_array_equal(z[f.atr14 > 6], np.full((f.atr14 > 6).sum(), 1.5))
    v = normalized(f.vol, 1.0)
    own = normalized(f.self, f.atr14)
    m = np.sqrt(z * v)
    narrow = np.clip(z, 0.75, 1.25)
    series = {
        "plain": np.ones(len(f)),
        "local": narrow,
        "local_cap": np.minimum(1.0, narrow),
        "narrow": np.clip(z, 0.85, 1.15),
        "uncapped": z,
        "local_mix": m,
        "local_std": np.sqrt(z * normalized(f.avgvol, 1.0)),
        "local_defense": narrow * np.minimum(1.0, np.sqrt(v)),
        "only_market": v,
        "slow": np.sqrt(narrow * np.clip(v, 0.75, 1.25)),
        "self": own,
        "growth": np.sqrt(own * z),
        "relative": normalized(f.cross75, f.atr14),
        "cross15": normalized(1.5 * f.cross, f.atr14),
    }
    for cap in (1.1, 1.2, 1.25, 1.3, 1.4, 1.5):
        series[f"small_{cap}"] = np.clip(z, 2 - cap, cap)
    for threshold in (1.0, 1.25, 1.5, 1.75, 2.0):
        series[f"panic_{threshold}"] = narrow * np.where(f.vol > threshold, 0.75, 1.0)
    return {k: scale(z) for k, z in series.items()}, f


def evaluate():
    results, examples, years, features = [], [], [], []
    for early in (False, True):
        a = History(early)
        options, f = plans(a)
        idx = (a.p[:, 0] != 0) & (a.days >= 20110101)
        inspect = f[idx].copy()
        inspect["code"] = a.x.stocks[np.abs(a.p[idx, 0]).astype(int)]
        inspect["factor"] = options["local"][idx]
        features.append(inspect)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            for path, rule in (("v4", BASE), ("mature", RULE)):
                ref = a.frame(s, rule)
                for name, w in options.items():
                    subset = name in PRIORITY and s in (20110101, 20200101, DIRECT)
                    for mode in (
                        (
                            "matched",
                            "direct",
                            "miss",
                            "open",
                            "late",
                            "tick",
                            "repair",
                            "minute",
                            "adverse",
                        )
                        if name in BROAD
                        else ("matched",)
                    ):
                        proxy = mode in ("repair", "minute")
                        rec = dict(start=s, path=path, allocation=name, mode=mode)
                        if not proxy:
                            z = replay(a, s, rule, w, mode)
                            if mode == "matched":
                                target = use(z).mean() / use(ref).mean()
                                neutral = replay(a, s, rule, np.full(len(w), target))
                                np.testing.assert_allclose(
                                    z.gain, ref.gain, rtol=1.0e-10, atol=1.0e-10
                                )
                                rec.update(
                                    constant=target * 0.5,
                                    same_gain=neutral.nav.iloc[-1] - 1,
                                    same_dd=neutral.drawdown.max(),
                                    vs_same=z.nav.iloc[-1] / neutral.nav.iloc[-1] - 1,
                                )
                        if proxy or (subset and mode == "matched"):
                            intraday = not proxy and s >= 20200101
                            q, t, _, state = ledger(
                                a.x,
                                a.p,
                                s,
                                (0.0, 0.0) if path == "v4" else (0.5, 1.0),
                                mode,
                                minute=intraday,
                                scale=w,
                                allow=maturity,
                            )
                            if proxy:
                                q["used"] = np.where(
                                    q.bought > 0, q.cash.shift() - q.cash, 0.0
                                )
                                z = q
                            else:
                                cols = [c for c in q if c != "verify"]
                                np.testing.assert_allclose(
                                    z[cols], q[cols], rtol=1e-9, atol=1e-10
                                )
                                rec["error"] = np.abs(
                                    z[cols].to_numpy() - q[cols].to_numpy()
                                ).max()
                                if intraday:
                                    rec.update(
                                        minute_dd=state["mark_dd"],
                                        worst_dd=state["worst_dd"],
                                        worst_date=state["worst_day"],
                                    )
                                if name in BROAD:
                                    years.extend(
                                        dict(start=s, path=path, allocation=name, **v)
                                        for v in intervals(z)
                                    )
                                if (
                                    name
                                    in ("plain", "local", "local_defense", "local_mix")
                                    and s == 20200101
                                ):
                                    examples.extend(
                                        dict(path=path, allocation=name, **deal)
                                        for deal in t
                                    )
                        results.append(dict(**rec, **stats(z)))
    write("local_inputs", pd.concat(features, ignore_index=True))
    write("local_trades", examples)
    write("local_year", years)
    z = write("local", results)
    print(
        z[
            (z.start == 20200101)
            & (z["mode"] == "matched")
            & z.allocation.isin(PRIORITY)
        ][["path", "allocation", "gain", "dd", "worst_dd", "mean_weight", "vs_same"]]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    write("broad", cross(True) + cross(False))
    evaluate()
