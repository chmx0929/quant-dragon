"""按年从非首名机会学习定价。交易日等权，所有标签观察期在预测年之前结束。"""

from __future__ import annotations

import numpy as np
from sklearn.ensemble import ExtraTreesRegressor

from .config import STARTS, PRIMARY, states, base, write, table, marked
from .account import simulate
from .cohort import build, HORIZON, TARGETS, MODIFY, VARIABLES
from .evaluate import summary

MODELS = ("constant", "linear", "trees")
DOMAINS = ("all", "gate")
THRESHOLD = 0.0005


def regress(train, response, by_day, test, seed, ntrees=48):
    """训练样本对每个日期归一，极端增量收益仅在拟合时截尾。"""
    w = 1 / np.bincount(by_day)[by_day]
    n = int(round(float(w.sum())))
    assert n == len(np.unique(by_day))
    valid = np.isfinite(train)
    den = np.maximum(w @ valid, 1e-9)
    mu = (w @ np.where(valid, train, 0.0)) / den
    xc = np.where(valid, train - mu, 0.0)
    sigma = np.sqrt((w @ (xc**2)) / den)
    sigma[sigma < 1e-6] = 1
    X = np.clip(xc / sigma, -5, 5)
    Z = np.clip(np.where(np.isfinite(test), test - mu, 0.0) / sigma, -5, 5)
    Y = np.clip(response, -0.15, 0.15)
    avg = w @ Y / n
    coef = np.linalg.solve(
        (X.T * w) @ X + np.eye(X.shape[1]) * 120, (X.T * w) @ (Y - avg)
    )
    trees = ExtraTreesRegressor(
        n_estimators=ntrees,
        random_state=seed,
        max_depth=4,
        max_features=0.55,
        min_samples_leaf=max(24, int(0.02 * len(X))),
        min_weight_fraction_leaf=0.015,
        n_jobs=1,
    )
    trees.fit(X, Y, sample_weight=w)
    return dict(
        constant=np.tile(avg, (len(test), 1)),
        linear=avg + Z @ coef,
        trees=trees.predict(Z),
    )


def train(pop):
    """每年的预测结果只从当年各首名的收盘特征和此前标签生成。"""
    x, t = pop.x, pop.t
    days = x.days
    rows, provenance = [], []
    assert pop.features.shape[1] == len(VARIABLES) and np.all(
        np.isfinite(pop.y[pop.sample])
    )
    for year in range(2017, 2027):
        window = year * 10000 + 101
        through = int(days.searchsorted(window))
        current = pop.universe & (days[t] // 10000 == year)
        if not current.any():
            continue
        for domain in DOMAINS:
            learn = (t + HORIZON < through) & (~pop.first)
            if domain == "gate":
                learn &= pop.gate
            prior = t[learn]
            n = len(np.unique(prior))
            used = n >= 60
            last = int(days[prior.max() + HORIZON]) if n else 0
            assert (
                last < window
                and not (current & learn).any()
                and not pop.first[learn].any()
            )
            provenance.append(
                dict(
                    year=year,
                    domain=domain,
                    rows=len(prior),
                    dates=n,
                    last_outcome=last,
                    active=used,
                    signals=current.sum(),
                )
            )
            if used:
                predictions = regress(
                    pop.features[learn],
                    pop.y[learn] - pop.y[learn, :1],
                    prior,
                    pop.features[current],
                    1729 + year,
                )
            else:
                predictions = {
                    model: np.zeros((current.sum(), len(TARGETS))) for model in MODELS
                }
            for model, scores in predictions.items():
                assert (
                    np.isfinite(scores).all() and np.max(np.abs(scores[:, 0])) < 1e-12
                )
                for day, vec in zip(days[t[current]], scores):
                    rows.append(
                        dict(
                            day=int(day),
                            domain=domain,
                            model=model,
                            **dict(zip(TARGETS, vec)),
                        )
                    )
    write("training", provenance)
    write("estimates", rows)


def choose(values, threshold=THRESHOLD):
    """以预留资金的增量收益选动作。每侧必须胜过原规则，未达阈值不动。"""
    out = np.zeros((len(values), 3), np.int64)
    out[:, 1] = -10000
    for col in range(3):
        k = np.flatnonzero(MODIFY[:, col] != MODIFY[0, col])
        s = values[:, k]
        pos = s.argmax(axis=1)
        ok = s.max(axis=1) > threshold
        out[ok, col] = MODIFY[k[pos[ok]], col]
    return out


def votes(x, threshold=THRESHOLD):
    df = table("estimates")
    ids = base(x)[:, 0]
    members = np.flatnonzero(ids != 0)
    menus = {}
    for domain in DOMAINS:
        predicted = []
        for model in MODELS:
            part = df[(df.domain == domain) & (df.model == model)].sort_values("day")
            assert np.array_equal(part.day.to_numpy(), x.days[members])
            v = np.tile([0, -10000, 0], (len(x.days), 1))
            v[members] = choose(part[TARGETS].to_numpy(), threshold)
            v[(ids < 0) & (v[:, 0] > 0), 0] = 0
            predicted.append(v)
            menus[f"{domain}_{model}"] = v
        # 维持原单记为最低卖价。三者中位数令每一项改动至少有两票支持。
        menus[domain + "_vote"] = np.median(predicted, axis=0).astype(np.int64)
    a, g = menus["all_vote"], menus["gate_vote"]
    match = np.tile([0, -10000, 0], (len(x.days), 1))
    for i in (0, 2):
        z = (a[:, i] * g[:, i]) > 0
        match[z, i] = np.sign(a[z, i]) * np.minimum(abs(a[z, i]), abs(g[z, i]))
    match[:, 1] = np.minimum(a[:, 1], g[:, 1])
    menus["agree"] = match
    return menus


def terms(x, choices, side):
    p = base(x)
    r = np.zeros((len(p), 5), dtype=np.int64)
    if side in ("buy", "both", "all"):
        p[:, 1] = np.minimum(0, p[:, 1] + choices[:, 0])
    if side in ("sell", "both", "all"):
        ok = choices[:, 1] > -10000
        r[ok, 0] = 1
        r[ok, 1] = choices[ok, 1]
        r[ok, 2] = 1
    if side in ("hold", "all"):
        p[:, 2] += choices[:, 2]
    return p, r


def evaluate(x):
    menus = votes(x)
    m = states(x)
    rows, annual, actions = [], [], []
    for start in STARTS[:-1]:
        for name in ["v4", *menus]:
            for side in (
                ("base",) if name == "v4" else ("buy", "sell", "both", "hold", "all")
            ):
                if name == "v4":
                    p, r = base(x), np.zeros((len(x.days), 5), np.int64)
                else:
                    p, r = terms(x, menus[name], side)
                for mode in PRIMARY:
                    f = simulate(x, r, start, mode=mode, p=p, m=m)
                    orders = f.order.to_numpy() > 0
                    h = x.days.searchsorted(start)
                    delta = (p[h:, 1:3] != base(x)[h:, 1:3]) & orders[:, None]
                    rows.append(
                        dict(
                            start=start,
                            name=name,
                            side=side,
                            mode=mode,
                            bid_changed=int(delta[:, 0].sum()),
                            period_changed=int(delta[:, 1].sum()),
                            **summary(f),
                        )
                    )
                    if (
                        mode == "matched"
                        and start == 20200101
                        and name in ("v4", "all_vote", "gate_vote", "agree")
                    ):
                        for year in range(2020, 2027):
                            annual.append(
                                dict(
                                    name=name,
                                    side=side,
                                    year=year,
                                    **marked(
                                        f, year * 10000 + 101, (year + 1) * 10000 + 101
                                    ),
                                )
                            )
    for key, menu in menus.items():
        for t in np.flatnonzero(base(x)[:, 0]):
            actions.append(
                dict(
                    signal=x.days[t],
                    policy=key,
                    bid_delta=menu[t, 0],
                    sell=menu[t, 1],
                    duration=menu[t, 2],
                )
            )
    z = write("transfer", rows)
    write("recommendations", actions)
    write("transfer_yearly", annual)
    show = z[
        (z["mode"] == "matched") & z.name.isin(["all_vote", "gate_vote", "agree", "v4"])
    ]
    print(
        (
            show.pivot(index=["name", "side"], columns="start", values="gain") * 100
        ).round(2)
    )


if __name__ == "__main__":
    data = build()
    train(data)
    evaluate(data.x)
