"""在冻结的入选方案附近检查价格、时间和数据来源。合并阶段只读取当时已知指标。"""

from __future__ import annotations

from copy import copy
from itertools import product

import numpy as np
import pandas as pd

from research.auction_v4_20261219.config import MODES
from research.auction_v4_20261219.exposure import scale
from research.auction_v4_20261219.reoffer import policy
from research.board_v4_20261220.accounts import brief
from research.ladder_v4_20261220.market import events, flow
from research.ladder_v4_20261220.parts import ALL, gate, lagged, masks
from research.ladder_v4_20261220.robust import CUTOFFS, REFERENCE, WINDOWS

from .accounts import STUDY
from .designs import G, Lab, Universe, decode
from .edge import PERIODS
from .sweep import measured, sweep

CANDIDATES = tuple(k for k in STUDY if k not in ("v4", "half_steady", "W")) + (
    "Safety",
    "AllWeather",
)
REPRESENT = (
    "D2",
    "A",
    "APE",
    "Best",
    "Stable",
    "Balance",
    "Lean",
    "Guard",
    "Safety",
    "AllWeather",
)


def metrics(lab, prices, budgets, start, mode):
    a = lab.a
    raw = np.array(prices, np.int32)
    offers = np.array([policy(*r[-2:]) for r in prices], float)
    return sweep(
        a.days,
        a.x.bars,
        a.p,
        a.cool,
        a.calm,
        raw,
        offers,
        budgets,
        lab.days.searchsorted(start),
        len(lab.days),
        MODES.index(mode),
    )


def nearby_mood(lab, selected):
    """报价、首名和出场不变。遍历当前 20/240、80 分位上下的日历和减仓比例。"""
    vals = list(product(WINDOWS, REFERENCE, CUTOFFS))
    flags = np.column_stack([masks(lab.u, w, h, c)["D2"] for w, h, c in vals])
    assert flags.shape[1] == 1950
    rows = []
    summary = []
    meta = pd.DataFrame(vals, columns=["window", "history", "cut"])
    labels = meta.assign(
        local=(
            meta.window.between(18, 22)
            & meta.history.between(220, 260)
            & meta.cut.between(78, 82)
        )
    )
    center = vals.index((20, 240, 80))
    np.testing.assert_array_equal(flags[:, center], lab.mask)
    rules = {k: decode(selected[k]) for k in CANDIDATES}
    for size in dict.fromkeys(r[7:] for r in rules.values()):
        base = lab.budget(size, keep=1.0)
        keys = [k for k, r in rules.items() if r[7:] == size]
        prices = [rules[k][:7] for k in keys]
        for keep in (0.25, 0.50, 0.75, 1.0):
            budget = np.ascontiguousarray(
                scale(
                    base[:, None]
                    * (1.0 - (1.0 - keep) * flags[:, : 1 if keep == 1.0 else len(vals)])
                )
            )
            for start, mode in PERIODS:
                v, n = metrics(lab, prices, budget, start, mode)
                for i, k in enumerate(keys):
                    item = lab.make(rules[k], keep=keep)
                    ref, b = measured(item, start, 0, mode)
                    idx = center if keep < 1 else 0
                    np.testing.assert_allclose(ref, v[i, idx], atol=1e-10)
                    np.testing.assert_array_equal(b, n[i])
                    baseline = brief(lab.make(rules[k]), start, mode)
                    for subset, mask in [
                        ("all", np.ones(len(vals), bool)),
                        ("local", labels.local.to_numpy()),
                    ]:
                        if keep == 1.0 and subset == "local":
                            continue
                        z = v[i, mask] if keep < 1 else v[i]
                        summary.append(
                            dict(
                                start=start,
                                mode=mode,
                                tag=k,
                                keep=keep,
                                scope=subset,
                                n=len(z),
                                fixed_gain=ref[0],
                                fixed_dd=ref[1],
                                gain_median=np.median(z[:, 0]),
                                low=np.quantile(z[:, 0], 0.05),
                                high=np.quantile(z[:, 0], 0.95),
                                dd_median=np.median(z[:, 1]),
                                worst_dd=z[:, 1].max(),
                                better=(z[:, 0] > baseline["gain"] + 1e-10).sum(),
                                safer=(z[:, 1] < baseline["dd"] - 1.0e-10).sum(),
                                both=(
                                    (z[:, 0] > baseline["gain"] + 1.0e-10)
                                    & (z[:, 1] < baseline["dd"] - 1.0e-10)
                                ).sum(),
                            )
                        )
                    if start == G and mode == "matched" and keep < 1:
                        rows.append(
                            labels.assign(
                                tag=k,
                                keep=keep,
                                gain=v[i, :, 0],
                                dd=v[i, :, 1],
                                score=v[i, :, 2],
                            )
                        )
    return dict(
        mood_grid=pd.concat(rows, ignore_index=True), mood_summary=pd.DataFrame(summary)
    )


def perturb_price(lab, selected):
    rows = []
    joint = []
    for k in REPRESENT:
        r = decode(selected[k])
        for field, deltas in (
            ("buy_leader", (-10, -5, -2, -1, 0, 1, 2, 5, 10)),
            ("buy_other", (-10, -5, -2, -1, 0, 1, 2, 5, 10)),
            ("leader", (-2, -1, 0, 1, 2)),
            ("other", (-2, -1, 0, 1, 2)),
            ("trail", (-2, -1, 0, 1, 2)),
            ("bp", (-10, -5, -2, -1, 0, 1, 2, 5, 10)),
            ("wait", (-1, 0, 1)),
        ):
            current = getattr(r, field)
            for d in deltas:
                if (current + d) < 0:
                    continue
                altered = r._replace(**{field: current + d})
                if altered.wait == 0 or altered.bp == 0:
                    altered = altered._replace(bp=0, wait=0)
                item = lab.make(altered)
                for start, mode in PERIODS:
                    result = brief(item, start, mode)
                    rows.append(
                        dict(
                            tag=k,
                            start=start,
                            mode=mode,
                            field=field,
                            delta=d,
                            value=current + d,
                            **{
                                key: result[key]
                                for key in ("n", "w", "win", "gain", "dd", "held")
                            },
                        )
                    )
        # 以 1 基点步长穷举两个买价和到期卖价的共同微调，超出主网格的一样保留。
        moves = [
            (i, j, z)
            for i, j, z in product(range(-5, 6), repeat=3)
            if min(i + r.buy_leader, j + r.buy_other, z + r.bp) >= 0
        ]
        temp = [
            (r.buy_leader + i, r.buy_other + j, *r[2:5], r.bp + z, r.wait)
            for i, j, z in moves
        ]
        for start, mode in PERIODS:
            raw, n = metrics(lab, temp, lab.budget(r[7:])[:, None].copy(), start, mode)
            win = n[:, 0] / n[:, 1]
            tab = pd.DataFrame(moves, columns=["lead_step", "other_step", "sell_step"])
            joint.append(
                tab.assign(
                    tag=k,
                    start=start,
                    mode=mode,
                    n=n[:, 1],
                    w=n[:, 0],
                    win=win,
                    gain=raw[:, 0, 0],
                    dd=raw[:, 0, 1],
                    score=raw[:, 0, 2],
                )
            )
            ref = brief(lab.make(r), start, mode)
            i = moves.index((0, 0, 0))
            np.testing.assert_allclose(
                [ref["gain"], ref["dd"], ref["win"]],
                [raw[i, 0, 0], raw[i, 0, 1], win[i]],
                atol=1e-10,
            )
    return dict(price_step=pd.DataFrame(rows), fine=pd.concat(joint, ignore_index=True))


def sources(lab, p, selected):
    rows = []
    configs = [
        ("price", {}),
        ("events", dict(overrides=events(p, True))),
        ("age120", dict(age=120)),
        ("unlocked", dict(remove_locked=True)),
        ("delay1", {}),
    ]
    for name, options in configs:
        u = (
            Universe(flow(p, **options), shared=(lab.u.a, lab.u.q))
            if options
            else lab.u
        )
        days = lab.days
        lag = int(name == "delay1")
        if lag:
            # 将两个新指标整体晚一天使用。原始截面、收盘和可用状态不提前或挪后。
            twin = copy(u)
            twin.books = u.books.copy()
            twin.atr = u.atr.copy()
            twin.budgets = u.budgets.copy()
            gate(twin, ALL, lag)
            twin.books["strength"] = twin.books["subset"]
            twin.atr["strength"] = twin.atr["subset"]
            u = twin
        alt = Lab(u)
        alt.mask = lagged(alt.mask, lag)
        for k in CANDIDATES:
            item = alt.make(decode(selected[k]))
            for start, mode in PERIODS:
                j = days.searchsorted(start)
                ref = brief(item, start, mode)
                rows.append(
                    dict(
                        source=name,
                        tag=k,
                        start=start,
                        mode=mode,
                        changed=(lab.mask[j:] != alt.mask[j:]).sum(),
                        plans=(alt.a.p[j:, 0] != lab.a.p[j:, 0]).sum(),
                        **{
                            key: ref[key]
                            for key in ("gain", "win", "dd", "n", "w", "held")
                        },
                    )
                )
    return pd.DataFrame(rows)


def run(p, lab, index):
    return {
        **nearby_mood(lab, index),
        **perturb_price(lab, index),
        "sources": sources(lab, p, index),
    }
