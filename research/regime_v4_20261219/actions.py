"""同样的高板信号，比较保持、减仓与跳过。L50X 是事后对照，首轮未封存。"""

from __future__ import annotations

from itertools import product
import numpy as np
import pandas as pd
from .validation import ASSUME, COLD, edge, persist, window
from .engine import SID, NORMAL, LOW, simulate
from .revisit import full_book
from .proof import account
from .nested import fixed, price, heat
from .refine import spec
from .families import overheat
from .panel import OUT
from .mechanism import variations


def programs(b):
    orig = fixed()
    return {
        k: b.plan(q)
        for k, q in {
            **{k: orig[k] for k in ("V4", "L50", "H12", "L50H")},
            "BOARD": spec(overheat()),
            "L50X": spec(price(), overheat()),
        }.items()
    }


def check_plan(b, items):
    from .shadow import regime

    dates = b.x.days.tolist()
    daily = list(
        zip(
            dates,
            b.m["count"].astype(int).tolist(),
            b.m.board.astype(int).tolist(),
            strict=True,
        )
    )
    for i, t in enumerate(dates[60:], 60):
        state = regime(t, dates[i - 60 : i + 1], daily[i - 60 : i + 1])
        if state.high:
            assert items["L50X"][i, SID] == items["BOARD"][i, SID] == 0
        else:
            np.testing.assert_array_equal(items["L50X"][i], items["L50"][i])
            np.testing.assert_array_equal(items["BOARD"][i], items["V4"][i])


def controls(b):
    # 只改参与高板统计的证券或高板窗口，不用实际交易结果选择阈值。
    v = variations(b)
    classic = programs(b)
    p = v["L50_H_older"].copy()
    blocked = p[:, NORMAL] < 0.5
    p[blocked, SID] = 0
    p[:, [NORMAL, LOW]] = b.base[:, [NORMAL, LOW]]
    return {**classic, "L50X_older": p}


def main():
    summary = []
    years = []
    changed = []
    compare = []
    grid = []
    for early in (False, True):
        b = full_book(early)
        x = b.x
        plans = programs(b)
        check_plan(b, plans)
        for start, period in COLD.items():
            if early != (period == "early"):
                continue
            for key, plan in plans.items():
                for mode in ASSUME:
                    f = simulate(x, plan, start, mode=mode)
                    orig, events, _, _ = account(x, plan, start, mode)
                    np.testing.assert_allclose(
                        f[orig.columns].to_numpy(), orig.to_numpy(), rtol=0, atol=2e-10
                    )
                    assert len(events) == int(f.sold.sum()) == int(f.bought.sum())
                    prior = dict(code=key, mode=mode, period=period, origin=start)
                    summary.append(dict(**prior, **window(f)))
                    for y in np.unique(f.index // 10000):
                        years.append(
                            dict(
                                **prior,
                                year=y,
                                **window(f, y * 10000 + 101, y * 10000 + 1231),
                            )
                        )
                    if period == "standard" and key == "L50X":
                        changed.extend(
                            dict(code=key, mode=mode, **record) for record in events
                        )
        if not early:
            for key, p in controls(b).items():
                for lo in (20200101, 20220101, 20240101, 20250116):
                    for mode in (
                        *ASSUME,
                        "bounded_tick",
                        "later",
                        "locked",
                        "adverse",
                        "open_only",
                    ):
                        f = simulate(x, p, lo, mode=mode)
                        compare.append(
                            dict(code=key, mode=mode, period=COLD[lo], **window(f))
                        )
        for length, high in product((3, 5, 7), (11, 12, 13)):
            for key, q in {
                "V4": {},
                "L50H": spec(price(), heat(length, high)),
                "L50X": spec(price(), overheat(length, high)),
            }.items():
                p = b.plan(q)
                for lo, period in COLD.items():
                    if early != (period == "early"):
                        continue
                    for mode in ASSUME:
                        f = simulate(x, p, lo, mode=mode)
                        grid.append(
                            dict(
                                code=key,
                                mode=mode,
                                period=period,
                                lookback=length,
                                high=high,
                                **window(f),
                            )
                        )
    a = persist("actions", edge(pd.DataFrame(summary), ["period", "mode"]))
    persist("actions_yearly", edge(pd.DataFrame(years), ["period", "year", "mode"]))
    persist("actions_stress", edge(pd.DataFrame(compare), ["period", "mode"]))
    persist(
        "actions_neighbors",
        edge(pd.DataFrame(grid), ["period", "mode", "lookback", "high"]),
    )
    persist("actions_fills", changed)
    # 交叉核对早先两轮的结果，不覆盖已经封存的原表。
    for name, keys in [
        ("summary", ["BOARD"]),
        ("followup_summary", ["V4", "L50", "H12", "L50H"]),
    ]:
        original = pd.read_csv(OUT / f"{name}.csv").set_index(
            ["code", "mode", "period"]
        )
        test = a[a.code.isin(keys)].set_index(["code", "mode", "period"])
        for k in ("w", "n", "win", "gain", "dd"):
            np.testing.assert_allclose(
                test[k], original.loc[test.index, k], rtol=0, atol=1e-9
            )
    print(
        a.query("code=='L50X'")[
            ["period", "mode", "w", "n", "gain", "dd", "diff_score"]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    main()
