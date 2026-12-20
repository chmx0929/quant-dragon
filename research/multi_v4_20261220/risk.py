"""风险配平和过去窗口预算缩放。均重放实际现金账户。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .engine import FIELDS, grid, sim
from .metrics import years
from .rules import STRESS
from .search import PERIODS
from .universe import MAIN, G, R


def resize(rule, rate):
    if isinstance(rule, dict):
        return {s: resize(v, rate) for s, v in rule.items()}
    return rule._replace(factor=rate)


def neutral(t, r, key, level, start, mode):
    """给新单整体乘常数，不给每日净值直接乘杠杆。取不放大本金的最近解。"""
    actual = sim(t, r, start, mode, keep=False)
    if actual[key] <= level + 1.0e-12:
        return 1.0, actual
    # 总额上限及最小申报可令目标量跳变，先粗分多个端点再细化最近的横穿区间。
    points = np.linspace(0.20, 1.0, 21)
    trial = [sim(t, resize(r, h), start, mode, keep=False) for h in points]
    diff = np.array([v[key] - level for v in trial])
    i = np.argmin(abs(diff))
    winner = (points[i], trial[i])
    for j in np.flatnonzero(np.diff(np.sign(diff)) != 0):
        left, u = points[j], points[j + 1]
        for _ in range(26):
            x = 0.5 * (left + u)
            y = sim(t, resize(r, x), start, mode, keep=False)
            if abs(y[key] - level) < abs(winner[1][key] - level):
                winner = x, y
            if (y[key] - level) * diff[j] >= 0:
                left = x
            else:
                u = x
    return winner


def study(t, q):
    eq = []
    train = []
    post = []
    preserve = []
    for name, r in q.items():
        for s in (G, MAIN, R):
            if s < G and isinstance(r, dict):
                continue
            for m in STRESS if s == G else ["matched"]:
                z = sim(t, r, s, m, keep=False)
                for key, x in [
                    ("vol", 0.15),
                    ("gross", 0.12),
                    ("vol", sim(t, q["D2"], s, m, keep=False)["vol"]),
                ]:
                    factor, out = neutral(t, r, key, x, s, m)
                    eq.append(
                        dict(
                            tag=name,
                            start=s,
                            mode=m,
                            match=key,
                            target=x,
                            original=z[key],
                            mult=factor,
                            error=out[key] - x,
                            attained=abs(out[key] - x) < 0.0001,
                            **out,
                        )
                    )
        for target in (0.15, 0.18):
            book = {}
            for w, at in zip(
                ("Pre", "Post24", "Post25"), (G, 20250101, 20260101), strict=True
            ):
                s, e = PERIODS[w]
                active = r[at] if isinstance(r, dict) else r
                z = sim(t, active, s, "matched", e, keep=False)
                multiplier = min(1.0, target / max(0.0001, z["vol"]))
                book[at] = resize(active, multiplier)
                assert s < e <= at
                train.append(
                    dict(
                        tag=name,
                        target=target,
                        asof=at,
                        start=s,
                        stop=e,
                        annual=z["vol"],
                        mult=multiplier,
                    )
                )
            for scene in STRESS:
                f, _ = sim(t, book, G, scene)
                post.extend(
                    dict(tag=name, mode=scene, target=target, **u) for u in years(f)
                )
        if isinstance(r, dict):
            continue
        for scene in STRESS:
            f, o = sim(t, r, G, scene)
            for ref in ("D2", "S", "W"):
                u, p = sim(t, q[ref], G, scene)
                sd = min(o["vol"], p["vol"])
                own, y = neutral(t, r, "vol", sd, G, scene)
                other, z = neutral(t, q[ref], "vol", sd, G, scene)
                preserve.append(
                    dict(
                        tag=name,
                        ref=ref,
                        mode=scene,
                        vol=sd,
                        mult=own,
                        ref_mult=other,
                        gain=y["gain"],
                        dd=y["dd"],
                        ref_gain=z["gain"],
                        ref_dd=z["dd"],
                        same=y["n"] == o["n"],
                        vol_diff=y["vol"] - z["vol"],
                    )
                )
    return dict(
        neutral=pd.DataFrame(eq),
        calibration=pd.DataFrame(train),
        calibrated=pd.DataFrame(post),
        paired_risk=pd.DataFrame(preserve),
    )


def anchors(t, q, obs):
    # 原 S 高板开关曾对早年新股集中行情敏感，仅替换减仓定义，保留信号时钟和其他风险因子。
    from research.regime_v4_20261219.evidence import limits

    from . import tilts
    from .universe import RISK

    _, z = limits()
    z = z.reindex(t.day)
    old = z.board.rolling(5).sum().ge(60).to_numpy()
    new = z.older_top.rolling(5).sum().ge(60).to_numpy()
    assert z.older_top.iloc[t.day.searchsorted(MAIN) - 4 :].notna().all()
    assert np.all(~new | old)
    rows = []
    for tag, r in q.items():
        rules = list(r.values()) if isinstance(r, dict) else [r]
        if not any(k.gate == 4 for k in rules):
            continue
        # 映射只修改该规则使用的预算列，low/high 的乘法差异用一致的 25% 档重建。
        for key, mask in [
            ("original", old),
            ("mature", new),
            ("off", np.zeros(len(old), bool)),
            ("dual", t.weak),
        ]:
            cols = sorted({u.weight for u in rules if u.gate == 4})
            weights = t.budget[:, : max(cols + [k.weight for k in rules]) + 1].copy()
            for col in cols:
                if col >= len(RISK):
                    name, factor, sign, span = tilts.decode(col, obs)
                    assert name == "D2"
                    pre = t.budget[4, 1] * np.where(old, 2.0, 1.0)
                    raw = np.minimum(
                        pre * (1.0 + obs[factor].to_numpy() * sign * span), 1.25
                    )
                else:
                    raw = t.budget[4, col] * np.where(old, 2.0, 1.0)
                weights[4, col] = (
                    np.rint(2500.0 * raw * np.where(mask, 0.5, 1.0)) / 2500.0
                )
            for s in (G, R) if isinstance(r, dict) else (G, R, MAIN):
                for mode in STRESS:
                    v = sim(t._replace(budget=weights), r, s, mode, keep=False)
                    if key == "original":
                        base = sim(t, r, s, mode, keep=False)
                        np.testing.assert_allclose(
                            list(v.values()), list(base.values()), atol=1e-10
                        )
                    rows.append(
                        dict(
                            tag=tag,
                            start=s,
                            mode=mode,
                            change=key,
                            flag=int(mask[t.day >= s].sum()),
                            **v,
                        )
                    )
    return pd.DataFrame(rows)


def changes(t, q):
    alts = []
    for tag, r in q.items():
        if isinstance(r, dict):
            continue
        trials = [("parent", r)]
        for z in (0, 6, 9, 12, 15, 18, 24):
            trials.append(("history_" + str(z), r._replace(record=z)))
        for z in (0.0, 0.025, 0.10, 0.15):
            trials.append(("minimum_" + str(z), r._replace(minsize=z)))
        for z in (0.03, 0.05, 0.075, 0.10, 0.15):
            trials.append(("dd_half_" + str(z), r._replace(gross_guard=z)))
        for z in (0.3, 0.4, 0.45, 0.5):
            trials.append(("base_" + str(z), r._replace(base=z)))
        if r.priority:
            for z in (0, 1, 2):
                trials.append(("priority_" + str(z), r._replace(priority=z)))
            for z in (0.0, 0.5, 1.0):
                trials.append(("correlation_" + str(z), r._replace(addon_cut=z)))
            for z in (0.625, 0.75, 0.875, 1):
                trials.append(("cap_" + str(z), r._replace(cap=z)))
            for z in (0.25, 0.5, 0.75, 1):
                trials.append(("secondary_" + str(z), r._replace(addon=z)))
        mat = np.array([v for _, v in trials])
        for s in (G, R, MAIN):
            for m, mode in enumerate(STRESS):
                data = grid(
                    t, mat, t.day.searchsorted(s), len(t.day), m, np.arange(len(FIELDS))
                )
                for (name, _), val in zip(trials, data, strict=True):
                    alts.append(
                        dict(
                            tag=tag,
                            origin=s,
                            mode=mode,
                            change=name,
                            **dict(zip(FIELDS, val, strict=True)),
                        )
                    )
    return pd.DataFrame(alts)
