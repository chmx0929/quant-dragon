"""时点内的风险分位。最高板与涨停比例仅使用有至少 60 次历史有效报价的主板股票。"""

from __future__ import annotations

from itertools import product
import numpy as np
import pandas as pd
from .engine import SID, NORMAL, LOW, simulate
from .proof import account
from .nested import fixed
from .revisit import full_book
from .validation import COLD, ASSUME, persist, edge, window


def channels(m, short=5, period=240):
    avg = m.per_amount.rolling(short).mean()
    denom = m.per_amount.shift().rolling(60).mean()
    raw = dict(
        vol=m.sse_1.rolling(20).std(),
        tail=m.drop_share.rolling(short).mean(),
        cash=avg / denom.where(denom > 0),
        limit=(m.m_hits / m.m_count).rolling(short).mean(),
        height=m.m_height.rolling(short).mean(),
    )
    positions = {}
    for key, s in raw.items():
        arr = s.to_numpy()
        prior = np.lib.stride_tricks.sliding_window_view(arr, period + 1)
        latest = prior[:, [-1]]
        tol = np.maximum(1.0, np.abs(latest)) * 1e-12
        percent = np.mean(prior[:, :-1] < latest - tol, axis=1)
        percent[~np.isfinite(prior).all(axis=1)] = np.nan
        positions[key] = np.r_[np.full(period, np.nan), percent]
    # 对照按超过历史 80 分位的波动倍数连续降低预算，最多减半。
    sigma = raw["vol"]
    ratio = sigma.shift().rolling(period).quantile(0.80) / sigma.where(sigma > 0)
    positions["factor"] = ratio.clip(0.5, 1).fillna(1).to_numpy()
    return pd.DataFrame(positions)


def signals(z, threshold):
    danger = z.vol.ge(threshold) | z["tail"].ge(threshold)
    hot = z[["cash", "limit", "height"]].ge(threshold).sum(axis=1) >= 2
    complete = z[["vol", "tail", "cash", "limit", "height"]].notna().all(axis=1)
    flags = {
        "V4": np.zeros(len(z), bool),
        "combined": hot & danger,
        "high_vol": z.vol.ge(threshold),
        "losses": z["tail"].ge(threshold),
        "heat": hot,
        "risk": danger,
        "either": danger | hot,
        "scarce": z.cash.le(1.0 - threshold),
    }
    result = {k: np.where(f & complete, 0.5, 1.0) for k, f in flags.items()}
    result["vol_target"] = np.where(complete, z.factor, 1.0)
    return result


def scaled(plan, fractions):
    p = plan.copy()
    for idx in (NORMAL, LOW):
        # 正式预算以基点为整数。保持不高于原额度。
        p[:, idx] = np.floor(p[:, idx] * fractions * 10000 + 1e-10) / 10000
    return p


def sensitivity(b):
    x = b.x
    rows = []
    for short, length in product((3, 5, 10), (120, 240, 480)):
        z = channels(b.m, short, length)
        for threshold in (0.75, 0.80, 0.85):
            factor = signals(z, threshold)["combined"]
            p = scaled(b.base, factor)
            for lo, name in COLD.items():
                if name == "early":
                    continue
                for mode in ASSUME:
                    f = simulate(x, p, lo, mode=mode)
                    n = len(f)
                    active = int(((factor[-n:] < 1) & (f.order.to_numpy() > 0)).sum())
                    rows.append(
                        dict(
                            short=short,
                            background=length,
                            threshold=threshold,
                            period=name,
                            mode=mode,
                            active=active,
                            **window(f),
                        )
                    )
    return pd.DataFrame(rows)


def main():
    records = []
    details = []
    for early in (False, True):
        b = full_book(early)
        x = b.x
        z = channels(b.m)
        flags = signals(z, 0.80)
        for cut in np.flatnonzero(b.base[:, SID])[::8]:
            if cut > 300:
                prefix = channels(b.m.iloc[: cut + 1])
                np.testing.assert_allclose(
                    prefix, z.iloc[: cut + 1], equal_nan=True, atol=1e-10, rtol=0
                )
        for key, factor in flags.items():
            p = scaled(b.base, factor)
            for lo, name in COLD.items():
                if early != (name == "early"):
                    continue
                for mode in ASSUME:
                    for base in ["V4", "L50"] if key == "combined" else ["V4"]:
                        plan = (
                            p if base == "V4" else scaled(b.plan(fixed()[base]), factor)
                        )
                        code = key if base == "V4" else key + "_discount"
                        f = simulate(x, plan, lo, mode=mode)
                        n = len(f)
                        placed = (factor[-n:] < 1) & (f.order.to_numpy() > 0)
                        if name == "standard":
                            other, _, _, _ = account(x, plan, lo, mode)
                            np.testing.assert_allclose(
                                f.nav, other.nav, atol=1e-10, rtol=0
                            )
                            if mode == "matched" and key == "combined" and base == "V4":
                                for j in np.flatnonzero(f.order):
                                    t = len(x.days) - n + j
                                    details.append(
                                        dict(
                                            signal=x.days[t],
                                            symbol=x.stocks[abs(int(plan[t, SID]))],
                                            reduced=placed[j],
                                            filled=bool(
                                                j + 1 < n and f.bought.iloc[j + 1]
                                            ),
                                            fraction=f.fraction.iloc[j],
                                            **z.iloc[t].to_dict(),
                                        )
                                    )
                        records.append(
                            dict(
                                code=code,
                                period=name,
                                mode=mode,
                                reduced=placed.sum(),
                                filled_reduced=int(
                                    (placed[:-1] & (f.bought.to_numpy()[1:] > 0)).sum()
                                ),
                                **window(f),
                            )
                        )
        if not early:
            nearby = sensitivity(b)
    persist("risk_orders", details)
    overview = persist("risk", edge(pd.DataFrame(records), ["period", "mode"]))
    base = overview[overview.code.eq("V4")].set_index(["period", "mode"])
    for k in ("score", "gain", "dd"):
        nearby[f"diff_{k}"] = (
            nearby[k]
            - nearby.set_index(["period", "mode"]).index.map(base[k]).to_numpy()
        )
    persist("risk_neighbors", nearby)
    print(
        overview.query("period=='standard' and mode=='matched'")[
            ["code", "reduced", "filled_reduced", "gain", "dd", "diff_score"]
        ]
        .round(4)
        .to_string(index=False)
    )
    print(
        overview.query("code=='combined'")[
            ["period", "mode", "filled_reduced", "diff_gain", "diff_dd", "diff_score"]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    main()
