"""平行名次反证。固定排序位置分别建账，从不递补，所有结果只用于外推性检验。"""

from __future__ import annotations
import numpy as np
import pandas as pd
from .panel import model, restore, cfg
from .inputs import Quotes, Inputs, QUOTES
from .engine import simulate, metrics, SID
from .validation import ASSUME, persist, edge
from .revisit import full_book
from .nested import fixed
from .policies import core


def universe(b, top=10):
    p = restore()
    x = b.x
    np.testing.assert_array_equal(p.days, x.days)
    rank_stock = np.full((len(x.days), top), -1, np.int32)
    for t in np.flatnonzero(b.gated):
        mask = p.eligible[t].copy()
        branch = cfg.LEADER if b.bull[t] else cfg.BREAKOUT
        for k in range(top):
            j = model.rank(p.f[t], mask, branch)[0]
            if j < 0:
                break
            rank_stock[t, k] = j
            mask[j] = False
    t, u = np.where(rank_stock >= 0)
    cols = rank_stock[t, u]
    unique, inv = np.unique(cols, return_inverse=True)
    ids = np.zeros(rank_stock.shape, dtype=np.int32)
    ids[t, u] = np.arange(len(t)) + 1
    codes = np.r_[[""], p.codes[cols]]
    feat = np.zeros((1 + len(t), 36), dtype=np.float32)
    feat[1:, 12] = p.f[t, cols, 12]
    index = np.vstack([[-1, -1], np.column_stack([t, inv])]).astype("i4")
    # 唯一需要按后续交易日读取的字段是结算行情。信号和策略先行确定。
    quotes = np.empty((len(p.days), len(unique), len(QUOTES)), float)
    for start in range(0, len(p.days), 32):
        dates = np.arange(start, min(start + 32, len(p.days)))
        quotes[start : start + 32] = p.bars(dates[:, None], unique[None, :])
    return Inputs(x.days, x.frame, ids, codes, feat, Quotes(quotes, index, x.days))


def main():
    b = full_book()
    x = universe(b)
    rows = []
    print("可用名次", (x.ids > 0).sum(axis=0), flush=True)
    for k in range(x.ids.shape[1]):
        s = core(x, ai=k, bi=k)
        if k == 0:
            np.testing.assert_array_equal(
                x.stocks[abs(s[:, SID].astype(int))],
                b.x.stocks[abs(b.base[:, SID].astype(int))],
            )
        for tag in ("V4", "L50", "H12", "L50H"):
            p = s.copy()
            for r in fixed()[tag].get("rules", []):
                b.apply(p, r)
            for lo, period in [
                (20170101, "full"),
                (20200101, "standard"),
                (20240101, "test"),
                (20250116, "direct"),
            ]:
                for mode in ASSUME:
                    f = simulate(x, p, lo, mode=mode)
                    if k == 0:
                        ref = simulate(b.x, b.plan(fixed()[tag]), lo, mode=mode)
                        np.testing.assert_array_equal(f.nav, ref.nav)
                    rows.append(
                        dict(
                            rank=k + 1, period=period, code=tag, mode=mode, **metrics(f)
                        )
                    )
    table = persist("transfer", edge(pd.DataFrame(rows), ["rank", "period", "mode"]))
    avg = table[
        (table["rank"] > 1) & (table["mode"] == "matched") & (table.code != "V4")
    ].groupby(["code", "period"])
    print(avg.diff_log.agg(["mean", "median", lambda v: (v > 0).sum()]).round(4))


if __name__ == "__main__":
    main()
