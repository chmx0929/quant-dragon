"""过去分位仓位试验。不取次日跳空、是否成交、成交后涨跌等特征。"""

from __future__ import annotations

from dataclasses import replace
from itertools import product

import numpy as np
import pandas as pd

from research.regime_v4_20261219 import inputs

from .engine import FIELDS, grid
from .rules import REF, STRESS
from .search import PERIODS
from .universe import RISK, G

INDIVIDUAL = {
    "r1": 0,
    "r3": 1,
    "r5": 2,
    "r20": 4,
    "body": 5,
    "loc": 6,
    "amount": 7,
    "price": 8,
    "vol_ratio": 9,
    "ma5": 12,
    "ma20": 14,
    "prior": 19,
    "rho": 25,
    "peer1": 28,
    "peer3": 29,
    "peer5": 30,
    "peer20": 32,
    "peerup": 33,
}
CLIMATE = [
    "above20",
    "advance",
    "market_vol",
    "sse_1",
    "breadth5",
    "drop_share",
    "count",
    "broken",
    "up",
    "down",
]
CORE = ("S", "D2", "W", "A", "Safety")


def rank(series, span, minimum, active=None):
    # 当前观察与此前有效值比较，更新历史在最后。浮点同值给中间秩。
    past = []
    h = np.zeros(len(series))
    if active is None:
        active = np.ones(len(series), bool)
    for i in np.flatnonzero(active & np.isfinite(series)):
        if len(past) >= minimum:
            a = np.asarray(past[-span:])
            h[i] = np.mean(np.sign(series[i] - a))
        past.append(series[i])
    return h


def factors(src, early=False, upto=None):
    x = inputs.load(early)
    m = x.frame.iloc[:upto].copy()
    t = src.tape
    day = t.day[:upto]
    n = len(m)
    np.testing.assert_array_equal(m.day, day)
    c = t.code[:n]
    eligible = c >= 0
    # 对两套市场门合并后的首名建立过去机会统计。未成交的历史信号同样可见。
    data = {}
    pick = np.where(t.leg[:n] == 0, x.ids[:n, 0], x.ids[:n, 1])
    np.testing.assert_array_equal(x.stocks[pick[eligible]], src.names[c[eligible]])
    for key, col in INDIVIDUAL.items():
        z = x.features[pick, col].astype(float)
        data[key] = rank(z, 60, 20, eligible)
    for L in (10, 40):
        arr = np.full((n, 10), np.nan)
        for i in np.flatnonzero(eligible):
            if i < L:
                continue
            f = t.bars[i + 1 - L : i + 1, c[i]]
            if np.any(f[:, :5] <= 0):
                continue
            ref, op, hi, lo, cl = f[:, :5].T
            r = cl / ref - 1
            tr = (np.maximum(ref, hi) - np.minimum(ref, lo)) / ref
            curve = np.r_[1.0, np.cumprod(1 + r)]
            gap = op / ref - 1
            market = m.sse_1.to_numpy()[i + 1 - L : i + 1]
            arr[i] = [
                tr.mean(),
                np.std(r),
                np.sqrt(np.mean(np.minimum(r, 0) ** 2)),
                np.std(gap),
                np.min(gap),
                (1 - curve / np.maximum.accumulate(curve)).max(),
                np.corrcoef(r, market)[0, 1]
                if np.std(market) > 1.0e-12 and np.std(r) > 1.0e-12
                else np.nan,
                np.mean(lo / ref - 1),
                r[-1] / max(np.std(r), 1.0e-6),
                np.mean(r > 0),
            ]
        for j, name in enumerate(
            (
                "atr",
                "std",
                "semi",
                "gap",
                "gapmin",
                "mdd",
                "indexcorr",
                "low",
                "surprise",
                "positive",
            )
        ):
            data[name + str(L)] = rank(arr[:, j], 60, 20, eligible)
    for k in CLIMATE:
        data["market_" + k] = rank(m[k].to_numpy(), 240, 80)
    for L in (5, 20, 60):
        for key, values in (
            ("marketVol", m.sse_1.rolling(L).std()),
            ("marketDrop", m.drop_share.rolling(L).mean()),
            ("marketTrend", m.sse.pct_change(L, fill_method=None)),
            ("marketAmt", m.amount / m.amount.shift().rolling(L).mean()),
            ("marketRise", m.advance.rolling(L).mean()),
            ("marketUpper", m["count"].rolling(L).mean()),
            ("density", pd.Series(eligible.astype(float)).rolling(L).sum()),
        ):
            data[key + str(L)] = rank(values.to_numpy(), 240, 80)
    data["risk_mix"] = (
        -(data["semi10"] + data["mdd40"] + data["gap40"] + data["marketVol20"]) * 0.25
    )
    data["peer_mix"] = (data["peer1"] + data["peerup"] + data["rho"]) / 3
    data["shape"] = (data["loc"] + data["body"] + data["vol_ratio"]) / 3
    data["market_mix"] = (
        data["marketTrend20"] - data["marketDrop5"] + data["marketRise5"]
    ) / 3
    data["leg"] = np.where(t.leg[:n] == 0, 1.0, -1.0)
    data["freq5"] = np.where(
        pd.Series(eligible).shift(1, fill_value=False).rolling(5, min_periods=1).sum()
        > 0,
        1.0,
        -1.0,
    )
    return pd.DataFrame(data, index=day)


AMPLITUDES = (0.15, 0.30, 0.45)
TEMPLATES = (0, 1, 2, 3)


def series(f):
    return [
        (c, sign, level) for c, sign, level in product(f.columns, (-1, 1), AMPLITUDES)
    ]


def append(a, features):
    # 先按单项仓位限幅，后应用原减半。令规则预算的精度与原 25% 档保持一致。
    z = series(features)
    gain = np.stack([1 + sign * m * features[c].to_numpy() for c, sign, m in z])
    t = a.tape
    assert len(features) == len(t.day)
    n = len(z)
    k = len(RISK)
    weights = np.zeros((len(t.budget), k + n * len(TEMPLATES), len(t.day)), float)
    weights[:, :k] = t.budget[:, :k]
    for j, i in enumerate(TEMPLATES):
        for g in range(5):
            # D2 和原 S 的因子放在原减半前。S 在旧门专用日也需按原振幅计算。
            amount = t.budget[g, i]
            if g == 4:
                old = a.meta["S_cut"].to_numpy(bool)
            else:
                old = t.weak if g == 0 else np.zeros(len(t.day), bool)
            h = np.where(old, 0.5, 1.0)
            mlt = (amount / h) * gain
            weights[g, k + j * n : k + (j + 1) * n] = (
                np.rint(2500.0 * np.minimum(mlt, 1.25) * h) / 2500.0
            )
    return replace(a, tape=t._replace(budget=weights))


def decode(j, f):
    if j < len(RISK):
        return (RISK[j], "", 0, 0.0)
    r, i = divmod(j - len(RISK), len(series(f)))
    return (RISK[TEMPLATES[r]], *series(f)[i])


def apply(r, i, f):
    return r._replace(
        weight=len(RISK) + TEMPLATES.index(r.weight) * len(series(f)) + int(i)
    )


def execute(a, f, extra):
    t = a.tape
    designs = {**REF, **extra}
    labels = series(f)
    n = len(labels)
    allrules = []
    for r in designs.values():
        allrules.extend([r] + [apply(r, i, f) for i in range(n)])
    b = np.asarray(allrules, float)
    picks = {}
    evidence = []
    common = []
    full = []
    flags = {}
    all_per = []
    for period, (s, e) in PERIODS.items():
        lo, hi = t.day.searchsorted([s, e or 20990101])
        result = np.stack(
            [
                grid(t, b, lo, hi, m, np.arange(11)).reshape(len(designs), n + 1, 11)
                for m in range(3)
            ]
        )
        gap = result[:, :, 1:, 0] - result[:, :, :1, 0]
        by = gap.min(axis=0)
        core = by[[list(designs).index(k) for k in CORE]]
        aux = 0.5 * np.median(core, axis=0) + 0.5 * core.min(axis=0)
        stable = np.repeat(aux.reshape(-1, 3).mean(axis=1), 3)
        # 不允许在基准交易路径被低额截断时，将条件变化说成纯仓位归因。
        pos = int(np.argmax(stable[1::3]) * 3 + 1)
        flags[period] = pos
        all_per.append(aux)
        for j, (name, direction, level) in enumerate(labels):
            common.append(
                dict(
                    window=period,
                    factor=name,
                    direction=direction,
                    size=level,
                    rank=aux[j],
                    near=stable[j],
                    selected=j == pos,
                    positive=int((core[:, j] > 0).sum()),
                    worst=core[:, j].min(),
                    median=np.median(core[:, j]),
                )
            )
        for h, (tag, r) in enumerate(designs.items()):
            scores = by[h]
            for opt, j in (
                ("common", pos),
                ("score", int(np.argmax(scores))),
                ("sharpe", int(np.argmax(result[0, h, 1:, 6]))),
            ):
                name, direction, level = labels[j]
                for m, scene in enumerate(STRESS):
                    z = result[m, h, j + 1]
                    evidence.append(
                        dict(
                            tag=tag,
                            window=period,
                            mode=scene,
                            by=opt,
                            factor=name,
                            direction=direction,
                            size=level,
                            id=j,
                            delta=gap[m, h, j],
                            **dict(zip(FIELDS[:11], z, strict=True)),
                        )
                    )
                if period == "Reg":
                    picks[opt + "_" + tag] = apply(r, j, f)
                if period in ("Pre", "Post24", "Post25"):
                    clock = (G, 20250101, 20260101)[
                        ("Pre", "Post24", "Post25").index(period)
                    ]
                    picks.setdefault("seq_" + opt + "_" + tag, {})[clock] = apply(
                        r, j, f
                    )
            if period == "Reg":
                for j, (name, direction, level) in enumerate(labels):
                    z = result[0, h, j + 1]
                    full.append(
                        dict(
                            tag=tag,
                            factor=name,
                            direction=direction,
                            size=level,
                            robust=scores[j],
                            **dict(zip(FIELDS[:11], z, strict=True)),
                        )
                    )
    joint = np.stack(all_per[-3:]).min(axis=0).reshape(-1, 3).mean(axis=1)
    j = int(np.argmax(joint)) * 3 + 1
    for tag, r in designs.items():
        picks["joint_" + tag] = apply(r, j, f)
    tables = dict(
        tilt=pd.DataFrame(evidence),
        common=pd.DataFrame(common),
        factor_grid=pd.DataFrame(full),
        factor_days=f.loc[t.code >= 0].rename_axis("day").reset_index(),
    )
    return tables, picks
