"""从短历史主板行情直接观察强势股的高低振幅分组差。观测不冒充可交易收益。"""

from __future__ import annotations
import numpy as np
import pandas as pd

from research.regime_v4_20261219.panel import restore, model, cfg
from .config import STARTS, DIRECT, HERE, filehash, table, write
from .balance import MAIN, clipped, weighted, exhaustive
from .exposure import scale, stock, stats, use
from .guarded import History, BASE
from .feedback import signal, feedback
from .evaluate import intervals
from .resilience import quick, compare

PIN = "e8dd6ce7e391d225fa91d00df39468e0426e53bb3465925d8ab86ad65677c8c7"
SERIES = (
    "strong",
    "broad",
    "up",
    "hot",
    "technical",
    "lagged",
    "strong2",
    "strong4",
    "leader",
    "positive",
)
HORIZONS = (1, 3, 5, 7, 10)
PRIMARY = (
    "plain",
    "D20half",
    "proxy",
    "active",
    "market",
    "lagged",
    "delayed",
    "full",
    "together",
    "all",
)


def snapshot(early):
    assert filehash(HERE / "PROXY_PLAN.md") == PIN
    p = restore(early)
    a = p.arrays
    prev = np.full((14, len(p.codes)), np.nan)
    f = pd.DataFrame({"day": p.days})
    for key in SERIES:
        for h in HORIZONS:
            f[f"{key}_{h}"] = np.nan
    counts = []
    for i, d in enumerate(p.days):
        y = p.f[i]
        ret = y[:, 0]
        close = y[:, 8]
        day_ok = (
            p.valid[i]
            & np.isfinite(ret)
            & np.isfinite(close)
            & (close > 0)
            & (a["open"][i] > 0)
        )
        old = prev.mean(axis=0)
        ref, op, hi, low = [
            a[key][i].astype(float) for key in ("ref", "open", "high", "low")
        ]
        good = (ref > 0) & (op > 0) & (hi >= low) & (low > 0) & (close > 0)
        prev[i % 14] = np.where(
            good,
            100 * (np.maximum(hi, ref) - np.minimum(low, ref)) / np.maximum(ref, 1.0),
            np.nan,
        )
        atr = prev.mean(axis=0)
        base = day_ok & (ret < 9.8) & (y[:, 5] > 0) & (y[:, 6] > 0.5) & (close > 2)
        strong = base & (ret > 3)
        branch = cfg.LEADER if p.market.above20.iloc[i] >= 0.5 else cfg.BREAKOUT
        _, _, _, detail = model._rank_parts(y, p.eligible[i], branch)
        tech = detail["technical"] & ((y[:, 12] >= 5) if branch == cfg.LEADER else True)
        masks = (
            strong,
            day_ok,
            day_ok & (ret > 0),
            base & (ret > 5),
            tech,
            strong,
            base & (ret > 2),
            base & (ret > 4),
            strong & (y[:, 5] > 1) & (y[:, 6] > 0.65),
            day_ok & (ret > 3) & (ret < 9.8) & (close > 2),
        )
        segment = a["mark"][i : i + 11].astype(float)
        # 观察组成员只由 d 及以前确定。后续若缺某日的估值，逐日延续当时最后可见值，不删除成员。
        missing = ~np.isfinite(segment) | (segment <= 0)
        for k in range(1, len(segment)):
            segment[k, missing[k]] = segment[k - 1, missing[k]]
        for title, mask in zip(SERIES, masks):
            value = old if title == "lagged" else atr
            at = mask & np.isfinite(value) & ~missing[0]
            n = int(at.sum())
            if n < 12:
                continue
            x = value[at]
            lo, hi = np.quantile(x, [1 / 3, 2 / 3])
            if lo >= hi:
                continue
            lower = at & (value <= lo)
            upper = at & (value >= hi)
            for h in HORIZONS:
                if i + h >= len(p.days):
                    continue
                # 只向第 d+h 行写入。历史不足的右尾不写入任何早日。
                high_return = (segment[h, upper] / segment[0, upper] - 1).mean()
                low_return = (segment[h, lower] / segment[0, lower] - 1).mean()
                f.at[i + h, f"{title}_{h}"] = high_return - low_return
                if title == "strong" and h == 5:
                    counts.append(
                        dict(
                            signal=d,
                            day=p.days[i + h],
                            n=n,
                            high=upper.sum(),
                            low=lower.sum(),
                            high_gain=high_return,
                            low_gain=low_return,
                            unpriced=missing[h, at].sum(),
                        )
                    )
    return f, counts


def average(y, n):
    v = y.rolling(n, min_periods=(n + 1) // 2).mean()
    v.iloc[: n - 1] = np.nan
    return v.to_numpy()


def plans(a):
    assert filehash(HERE / "PROXY_PLAN.md") == PIN
    f = table("proxy_observations")
    f = f[f.day.between(a.days[0], a.days[-1])].reset_index(drop=True)
    np.testing.assert_array_equal(a.days, f.day)
    z = clipped(stock(a, 14)[0].atr.to_numpy())
    half = 1 + 0.5 * (z - 1.0)
    current = average(f.strong_5, 20)
    delayed = signal(a.days, feedback(a))
    recent = current > 0
    prior = delayed > 0

    def on(flag):
        return np.where(flag, half, 1.0)

    options = {
        "plain": np.ones(len(z)),
        "D20half": on(prior),
        "proxy": on(recent),
        "active": half,
        "market": on(average(f.broad_5, 20) > 0),
        "lagged": on(average(f.lagged_5, 20) > 0),
        "delayed": on(average(f.strong_5.shift(), 20) > 0),
        "full": np.where(recent, z, 1.0),
        "together": on(prior & recent),
        "all": on(prior | recent),
        "fallback": on(np.where(np.isfinite(delayed), prior, recent)),
        "off": on(current <= 0),
    }
    for tag in SERIES:
        for h in HORIZONS:
            for n in (10, 15, 20, 25, 30, 40, 60):
                options[f"{tag}_{h}_{n}"] = on(average(f[f"{tag}_{h}"], n) > 0)
    return {tag: scale(w) for tag, w in options.items()}, current, delayed


def study():
    rows, sweep, annual, features = [], [], [], []
    for early in (False, True):
        a = History(early)
        weights, current, delayed = plans(a)
        mask = (a.p[:, 0] != 0) & (a.days >= 20110101)
        features.append(
            pd.DataFrame(
                dict(
                    day=a.days[mask],
                    code=a.x.stocks[abs(a.p[mask, 0]).astype(int)],
                    observed=current[mask],
                    feedback=delayed[mask],
                    factor=weights["proxy"][mask],
                )
            )
        )
        for s in STARTS[-1:] if early else STARTS[:-1]:
            ref = a.frame(s, BASE)
            v = quick(ref.to_numpy())
            for name, w in weights.items():
                b = weighted(a, w)
                if name not in PRIMARY:
                    z = b.run(s, BASE)
                    result = quick(z)
                    sweep.append(
                        dict(
                            start=s,
                            name=name,
                            changed=(
                                np.abs(z[:, 9] - ref.fraction.to_numpy()) > 1.0e-10
                            ).sum(),
                            **compare(v, result),
                        )
                    )
                    continue
                for mode in (
                    "matched",
                    "direct",
                    "open",
                    "miss",
                    "late",
                    "tick",
                    "adverse",
                    "minute",
                    "repair",
                ):
                    detail = mode == "matched" and s in (MAIN, DIRECT)
                    f, tx, info = exhaustive(a, w, "v4", s, mode, detail)
                    key = dict(start=s, name=name, mode=mode)
                    if mode == "matched":
                        mult = use(f).mean() / use(ref).mean()
                        fixed = weighted(a, np.full(len(w), mult)).run(s, BASE)
                        info.update(
                            vs_same=f.nav.iloc[-1] / fixed[-1, 0] - 1,
                            changed=(abs(f.fraction - ref.fraction) > 1.0e-10).sum(),
                        )
                        np.testing.assert_allclose(
                            f.gain, ref.gain, rtol=1e-10, atol=1.0e-10
                        )
                        if detail:
                            annual.extend(dict(**key, **r) for r in intervals(f))
                    rows.append(dict(**key, **stats(f), **info))
    write("proxy_inputs", pd.concat(features, ignore_index=True))
    write("proxy_year", annual)
    write("proxy_grid", sweep)
    u = write("proxy", rows)
    print(
        u[(u.start == MAIN) & (u["mode"] == "matched")][
            ["name", "gain", "dd", "worst_dd", "mean_weight", "vs_same", "changed"]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    q, c = snapshot(True)
    f, n = snapshot(False)
    write("proxy_observations", pd.concat([q, f], ignore_index=True))
    write("proxy_groups", c + n)
    study()
