"""预先固定第二轮的局部扰动网格。只归纳分布，不以扰动结果换参数。"""

from __future__ import annotations
from itertools import product
import hashlib
from .census import curves
import numpy as np
import pandas as pd
from .validation import select, persist, COLD, ASSUME
from .revisit import batch, full_book
from .development import score
from .refine import rule, spec
from .nested import price, heat

AXES = {
    "ratio": (
        0.75,
        0.8,
        0.85,
        0.875,
        0.90,
        0.925,
        0.95,
        0.975,
        1.0,
        1.025,
        1.05,
        1.10,
        1.15,
    ),
    "bp": tuple(range(0, 86, 5)),
    "short": (5, 10, 12, 15, 18, 20, 22, 25, 30, 40),
    "long": (30, 40, 45, 50, 55, 60, 65, 70, 75, 90, 120),
    "n": (1, 2, 3, 4, 5, 6, 7, 8, 10, 15),
    "high": (8, 9, 10, 11, 12, 13, 14, 15, 16, 18),
    "ratio_budget": (0.25, 0.5, 0.75, 1.0),
    "offset": (0, 1, 2, 3),
}
CENTER = dict(
    ratio=0.95, bp=50, short=20, long=60, n=5, high=12, ratio_budget=0.5, offset=0
)
JOINT = (
    (0.90, 0.925, 0.95, 0.975, 1.0),
    (30, 40, 50, 60),
    (15, 20, 25),
    (50, 60, 75),
    (3, 5, 7),
    (11, 12, 13),
)


def prepare(b, params):
    r = {**CENTER, **params}
    a, t, n = r["short"], r["long"], r["n"]
    lag = r["offset"]
    turnover = b.m["count"]
    k = f"sample_{a}_{t}_{lag}"
    q = f"height_day_{n}_{lag}"
    if k not in b.values:
        y = turnover.rolling(a).mean() / turnover.rolling(t).mean().shift(1).replace(
            0, np.nan
        )
        b.values[k] = y.shift(lag).to_numpy()
    if q not in b.values:
        b.values[q] = b.m.board.rolling(n).mean().shift(lag).to_numpy()
    return spec(
        rule("cheaper", r["bp"], [k, r["ratio"], -1]),
        rule("thin", r["ratio_budget"], [q, r["high"], 1]),
    )


def local(b):
    labels = []
    choices = [{}]
    for k, values in AXES.items():
        for v in values:
            labels.append(dict(axis=k, value=v, same=v == CENTER[k]))
            choices.append(prepare(b, {k: v}))
    for point in product(*JOINT):
        params = dict(zip(list(CENTER)[:6], point))
        labels.append(
            dict(
                axis="joint",
                value=0,
                same=all(CENTER[k] == v for k, v in params.items()),
                **params,
            )
        )
        choices.append(prepare(b, params))
    np.testing.assert_array_equal(
        b.plan(prepare(b, CENTER)), b.plan(spec(price(), heat()))
    )
    return labels, choices


def summarize(s, sz, labels, windows, modes):
    d = score(s, sz)
    rows = []
    for j, period in enumerate(windows):
        for u, mode in enumerate(modes):
            for i, details in enumerate(labels, 1):
                data = s[i, j, u]
                ref = s[0, j, u]
                rows.append(
                    dict(
                        **details,
                        period=period,
                        mode=mode,
                        closed=data[2],
                        win=data[3] / max(data[2], 1),
                        gain=data[0] - 1,
                        dd=data[1],
                        diff_win=data[3] / max(data[2], 1) - ref[3] / ref[2],
                        diff_log=np.log(data[0] / ref[0]),
                        diff_dd=data[1] - ref[1],
                        diff_score=d[i, j, u] - d[0, j, u],
                    )
                )
    return pd.DataFrame(rows)


def aggregate(z, variables):
    rows = []
    for keys, tab in z.groupby(variables, sort=False):
        info = dict(zip(variables, keys))
        rows.append(
            dict(
                **info,
                n_config=len(tab),
                win_score=int((tab.diff_score > 1e-10).sum()),
                win_gain=int((tab.diff_log > 1e-10).sum()),
                win_dd=int((tab.diff_dd < -1e-10).sum()),
                win_rate=int((tab.diff_win > 1e-10).sum()),
                pace=int((abs(tab.diff_score) < 1e-10).sum()),
                # 收益、胜率、回撤均不劣且至少有一项改善。
                dominate=int(
                    (
                        (tab.diff_score > 1e-10)
                        & (tab.diff_log >= -1e-10)
                        & (tab.diff_dd <= 1e-10)
                        & (tab.diff_win >= -1e-10)
                    ).sum()
                ),
                q05=tab.diff_log.quantile(0.05),
                q50=tab.diff_log.median(),
                q95=tab.diff_log.quantile(0.95),
                worst_dd=tab.dd.max(),
                med_dd=tab.dd.median(),
            )
        )
    return rows


def first(b):
    candidates = select()
    choices = [{}]
    labels = []
    for code, row in candidates.items():
        for change, definition in row["neighbors"].items():
            labels.append(dict(code=code, changed=change))
            choices.append(definition)
    spans = {
        "development": (20170101, 20231231),
        "test": (20240101, 20261231),
        "direct": (20250116, 20261231),
        "standard": (20200101, 20261231),
    }
    s, sz = batch(b, choices, spans)
    tab = summarize(s, sz, labels, spans, ASSUME)
    persist("first_sensitivity", tab)
    persist("first_neighbors", aggregate(tab, ["code", "period", "mode"]))


def run():
    snapshots = []
    summary = []
    for early in (False, True):
        b = full_book(early)
        if not early:
            first(b)
        labels, choices = local(b)
        spans = {
            period: (start, 20261231)
            for start, period in COLD.items()
            if (start < 20170101) == early
        }
        s, sz = batch(b, choices, spans)
        tab = summarize(s, sz, labels, spans, ASSUME)
        snapshots.append(tab[tab.axis != "joint"].dropna(axis=1, how="all"))
        joint = tab[tab.axis == "joint"]
        summary.extend(aggregate(joint, ["period", "mode"]))
        keep = [s for s, rec in zip(choices[1:], labels) if rec["axis"] == "joint"]
        for period, (start, _) in spans.items():
            lo = b.x.days.searchsorted(start)
            signatures = [[], []]
            for i in range(0, len(keep), 128):
                nav = curves(
                    b.x.days[lo:],
                    b.x.bars,
                    np.stack([b.plan(s)[lo:] for s in keep[i : i + 128]]),
                )
                for m in (0, 1):
                    signatures[m].extend(
                        hashlib.sha256(path).digest() for path in nav[:, m]
                    )
            for m, mode in enumerate(ASSUME):
                result = next(
                    v for v in summary if v["period"] == period and v["mode"] == mode
                )
                z = joint[joint.period.eq(period) & joint["mode"].eq(mode)].copy()
                z["key"] = signatures[m]
                z = z.drop_duplicates("key")
                result["unique_nav"] = len(z)
                result["unique_gain"] = int((z.diff_log > 1e-10).sum())
                result["unique_score"] = int((z.diff_score > 1e-10).sum())
    persist("sensitivity", pd.concat(snapshots, ignore_index=True))
    r = persist("sensitivity_joint", summary)
    print(r.round(4).to_string(index=False))


if __name__ == "__main__":
    run()
