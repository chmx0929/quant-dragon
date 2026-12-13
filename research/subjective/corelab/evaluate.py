"""冻结后只按同一行参数核算复核期、完整账户、短窗和迁移结果。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .account import segments
from .common import (
    END,
    OUT,
    PERIODS,
    PRIMARY,
    RULE,
    SELECT_END,
    TRAIN_END,
    digest,
    save,
)
from .grid import cache, compact, init
from .pipeline import locked, verify_prefix
from .verify import one


def passes(dev_ok, sw, fine):
    """不按复核结果更换参数。所有阈值、对照来源和方向均在试验前固定。"""
    return dict(
        training=bool(dev_ok),
        sw_count=bool(sw["closed"] >= 20),
        sw_dates=bool(sw["entry_days"] >= 12),
        sw_win=bool(sw["win"] >= 55),
        sw_drawdown=bool(sw["dd"] <= 25),
        sw_positive=bool(sw["total"] > 0),
        sw_drop_best=bool(sw["ex_best"] > 0),
        fine_positive=bool(fine["total"] > 0),
    )


def review(threads):
    freeze = locked()
    rule = freeze["rule"]
    p, z = init(END, threads)
    summaries = []
    checks = []
    review = {}
    stable = pd.read_csv(OUT / "selection.csv", encoding="utf-8-sig").iloc[0]
    if any(int(stable[k]) != rule[k] for k in RULE):
        raise ValueError("冻结参数与筛选结果不一致")
    for src in (*PRIMARY, "ths"):
        if src in PRIMARY:
            checks.append(verify_prefix(p, src, SELECT_END, True))
            checks.append(verify_prefix(p, src, TRAIN_END, False))
        archive = cache(p, src, src == "ths")
        rows, claims, index, meta = archive
        b = compact(p, rows, index, rule)
        market = z, segments(index)
        print(src, "行数", len(rows), "通过入场", len(b[0]), flush=True)
        for w in PERIODS if src in PRIMARY else ("short",):
            prefix = ("" if w == "train" else "sel_") + src + "_"
            paired = (
                {
                    k: stable[prefix + k]
                    for k in ("closed", "total", "win", "dd", "entry_days")
                }
                if w in ("train", "select")
                else None
            )
            summary, trace, tr = one(
                rule, p, z, archive, w, OUT / "winner" / src / w, market, b, paired
            )
            if w == "review":
                review[src] = summary
            summaries.append(dict(source=src, period=w, **summary))
            print(
                src,
                w,
                *(
                    round(summary[k], 3)
                    for k in ("total", "win", "dd", "closed", "open")
                ),
                flush=True,
            )
        if src in PRIMARY:
            # 只用截点及之前日线重新计算指标、排名，并按实际代码比较候选和确认时间。
            for cutoff in (TRAIN_END, SELECT_END):
                q, shortbars = init(cutoff, threads)
                pre = cache(q, src)
                sub = compact(q, pre[0], pre[2], rule)
                last = len(q.days)
                prefix = b[0][b[0][:, 0] < last]
                np.testing.assert_array_equal(p.gates[:, :last], q.gates)
                np.testing.assert_array_equal(b[0][: len(prefix), :7], sub[0][:, :7])
                np.testing.assert_array_equal(
                    claims[prefix[:, 7]], pre[1][sub[0][:, 7]]
                )
                _, tt, _ = one(
                    rule, q, shortbars, pre, (PERIODS["long"][0], cutoff), book=sub
                )
                base = pd.read_csv(OUT / "winner" / src / "long" / "nav.csv")
                np.testing.assert_allclose(
                    tt[:, 0], base.nav.to_numpy()[: len(tt)], rtol=0, atol=1e-9
                )
                chk = next(
                    c for c in checks if c["source"] == src and c["cutoff"] == cutoff
                )
                chk.update(
                    candidate_count=len(prefix),
                    nav_days=len(tt),
                    max_delta=float(
                        np.max(np.abs(tt[:, 0] - base.nav.to_numpy()[: len(tt)]))
                    ),
                )
                del q, pre, sub, shortbars
        del archive, rows, index, claims, b, market
    test = passes(freeze["passed"], review["sw"], review["fine"])
    pd.DataFrame(summaries).to_csv(
        OUT / "summary.csv", index=False, encoding="utf-8-sig"
    )
    save(
        OUT / "review.json",
        dict(
            frozen=digest(OUT / "frozen.json"),
            tests=test,
            passed=all(test.values()),
            prefixes=checks,
            summary=digest(OUT / "summary.csv"),
        ),
    )
    print(test, flush=True)
