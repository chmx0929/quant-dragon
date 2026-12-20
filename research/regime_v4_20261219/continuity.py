"""跨越原验证包 2016/2017 年分界的长压力段。完整延续两分支已平仓记录。"""

from __future__ import annotations
import numpy as np
import pandas as pd
from .inputs import load, Inputs, Quotes
from .policies import Book
from .engine import simulate, SID
from .nested import fixed
from .proof import account
from .validation import window, edge, persist, ASSUME


def stitch():
    items = [load(True), load()]
    assert items[0].days[-1] == 20161230 and items[1].days[0] == 20170103
    days = np.concatenate([x.days for x in items])
    m = pd.concat([x.frame for x in items], ignore_index=True)
    ids = np.zeros((len(days), 12), np.int32)
    names = [""]
    features = [np.full(36, np.nan, np.float32)]
    rows = [-1]
    shift = 0
    original = []
    # 只为已经通过市场门的原始首名分配全局编号。剔除前的首名也要保留，才能复验首名动量门。
    for x in items:
        b = Book(x)
        original.extend(x.stocks[abs(b.base[:, SID].astype(int))])
        for k in np.flatnonzero(b.gated):
            leg = int(not b.bull[k])
            sid = x.ids[k, leg]
            if sid:
                ids[k + shift, leg] = len(names)
                names.append(x.stocks[sid])
                rows.append(k + shift)
                features.append(x.features[sid])
        shift += len(x.days)
    symbols = np.unique(names)
    q = np.full((len(days), len(symbols), 15), np.nan)
    shift = 0
    for x in items:
        key, loc = np.unique(x.stocks[1:], return_index=True)
        cols = np.flatnonzero(np.isin(symbols, key))
        c = x.bars.index[loc[key.searchsorted(symbols[cols])] + 1, 1]
        for t in range(0, len(x.days), 50):
            count = min(50, len(x.days) - t)
            q[shift + t : shift + t + count, cols] = x.bars.values[t : t + count, c]
        shift += len(x.days)
    index = np.column_stack([rows, symbols.searchsorted(names)]).astype("i4")
    combined = Inputs(
        days, m, ids, np.array(names), np.asarray(features), Quotes(q, index, days)
    )
    b = Book(combined)
    np.testing.assert_array_equal(
        combined.stocks[abs(b.base[:, SID].astype(int))], np.asarray(original)
    )
    return b


def main():
    b = stitch()
    x = b.x
    rows = []
    starts = []
    for code, s in fixed().items():
        p = b.plan(s)
        for mode in ASSUME:
            f = simulate(x, p, 20110101, mode=mode)
            assert not f.held.loc[20161230] and not f.order.loc[20161230]
            independent, _, _, _ = account(x, p, 20110101, mode)
            np.testing.assert_allclose(f.nav, independent.nav, rtol=0, atol=2e-10)
            for lo in (20110101, 20170101, 20200101, 20240101, 20250116):
                rows.append(
                    dict(
                        code=code,
                        mode=mode,
                        origin=20110101,
                        reported_from=lo,
                        **window(f, lo),
                    )
                )
            if code not in ("V4", "H12", "L50", "L50H"):
                continue
            monthly = x.days[np.flatnonzero(np.r_[True, np.diff(x.days // 100) != 0])]
            for lo in monthly[(monthly >= 20110101) & (monthly <= x.days[-242])]:
                path = simulate(x, p, int(lo), mode=mode)
                starts.append(dict(code=code, mode=mode, origin=lo, **window(path)))
    d = persist("continuity", edge(pd.DataFrame(rows), ["reported_from", "mode"]))
    persist("joined_starts", edge(pd.DataFrame(starts), ["origin", "mode"]))
    print(
        d[d.code.isin(["V4", "L50H"]) & d.reported_from.isin([20110101, 20200101])][
            ["code", "mode", "reported_from", "w", "n", "gain", "dd", "diff_score"]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    main()
