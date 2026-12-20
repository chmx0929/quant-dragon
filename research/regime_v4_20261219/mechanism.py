"""留出已打开。把高板、新股、涨停家数标准化与报价缓冲分别拆开核验。"""

from __future__ import annotations
import numpy as np
import pandas as pd
from .engine import SID, CAP, NORMAL, LOW, simulate, metrics
from .execution import walk
from .revisit import full_book
from .nested import fixed
from .validation import ASSUME, edge, persist
from .panel import OUT
from .proof import account

SLICES = {
    20200101: "standard",
    20220101: "from22",
    20240101: "test",
    20250116: "direct",
}


def cold(v):
    current = v.rolling(20, min_periods=20).sum()
    prior = v.shift().rolling(60, min_periods=60).sum()
    return (60 * current < 19 * prior).to_numpy()


def variations(b):
    m = b.m.set_index("day")
    limits = pd.read_csv(OUT / "daily_limits.csv").set_index("day").reindex(m.index)
    cutoff = limits.older_top.rolling(5).mean().ge(12).to_numpy()
    exclude = cold(limits.older_hits)
    public = cold(m["count"] / (m.up + m.down))
    main = cold(m.m_hits / m.m_count)
    raw = cold(m["count"])
    high = m.board.rolling(5).mean().ge(12).to_numpy()
    np.testing.assert_array_equal(raw, b.values["lim_ratio20_60"] < 0.95)
    original = b.base

    def policy(cool=None, hot=None, level=50):
        p = original.copy()
        if cool is not None:
            p[cool, CAP] -= level
        if hot is not None:
            p[hot, NORMAL] *= 0.5
            p[hot, LOW] *= 0.5
        return p

    for code, c, h in (
        ("V4", None, None),
        ("L50", raw, None),
        ("H12", None, high),
        ("L50H", raw, high),
    ):
        np.testing.assert_array_equal(policy(c, h), b.plan(fixed()[code]))
    # 仅用于分解历史集中度。带 DROP 的反事实不会用作可部署规则。
    remove_ipo = high & ((m.index >= 20220101) | cutoff)
    items = {
        "V4": original,
        "L50": policy(raw),
        "H12": policy(hot=high),
        "L50H": policy(raw, high),
        "H_older": policy(hot=cutoff),
        "L50_H_older": policy(raw, cutoff),
        "L_older": policy(exclude),
        "BOTH_older": policy(exclude, cutoff),
        "L_share": policy(public),
        "L_main": policy(main),
        "L25": policy(raw, level=25),
        "DROP_20210406": policy(raw, high & (m.index != 20210406)),
        "DROP_ipo20_21": policy(raw, remove_ipo),
    }
    return items


def run():
    b = full_book()
    x = b.x
    plans = variations(b)
    rows = []
    buffers = []
    for start, period in SLICES.items():
        for mode in ASSUME:
            for code, plan in plans.items():
                frame = simulate(x, plan, start, mode=mode)
                o = (frame.order > 0).to_numpy()
                v = plan[-len(frame) :]
                assert (v[o, SID] != 0).all()
                if period == "standard":
                    actual, _, _, _ = account(x, plan, start, mode)
                    np.testing.assert_allclose(
                        actual.nav, frame.nav, rtol=0, atol=1e-10
                    )
                rows.append(
                    dict(
                        code=code,
                        period=period,
                        mode=mode,
                        cut_orders=((v[:, CAP] < b.base[-len(frame) :, CAP]) & o).sum(),
                        thin_orders=((v[:, NORMAL] < 0.5) & o).sum(),
                        **metrics(frame),
                    )
                )
            for code, key, offset in (
                ("V4", "V4", 0),
                ("L50", "L50", 0),
                ("L25", "L25", 0),
                ("L50_1", "L50", 1),
                ("L50_2", "L50", 2),
            ):
                for w in range(1, 6):
                    frame = walk(
                        x, plans[key], start, mode, penetration=w, safety=offset
                    )
                    d = metrics(frame)
                    d.pop("veto")
                    buffers.append(
                        dict(code=code, period=period, mode=mode, width=w, **d)
                    )
        print(period, flush=True)
    a = persist("mechanism", edge(pd.DataFrame(rows), ["period", "mode"]))
    c = persist("buffer", edge(pd.DataFrame(buffers), ["period", "mode", "width"]))
    print(
        a.query("period=='standard' and mode=='matched'")[
            ["code", "cut_orders", "thin_orders", "gain", "dd", "w", "n", "diff_score"]
        ].round(4)
    )
    print(
        c.query("mode=='matched'").groupby(["period", "code"]).diff_gain.min().round(4)
    )


if __name__ == "__main__":
    run()
