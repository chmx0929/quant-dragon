"""从全截面逐日重算主板情绪。上一交易日的样本先固定，随后才读今天的涨跌。"""

from __future__ import annotations
import numpy as np
import pandas as pd


def cohort(p, stop=None):
    n = len(p.days) if stop is None else stop
    f = p.f
    a = p.arrays
    count = len(p.codes)
    prev = np.zeros(count, bool)
    last_hot = np.zeros(count, bool)
    prior_board = np.zeros(count, int)
    active_count = np.zeros(count, int)
    amount = np.zeros(count)
    records = []
    for t in range(n):
        r = f[t, :, 0].astype(float)
        ok = p.valid[t] & np.isfinite(r) & np.isfinite(f[t, :, 7]) & (a["open"][t] > 0)
        current = ok & (active_count >= 60)
        px = np.rint(f[t, :, 8].astype(float) * 100.0)
        at_limit = ok & (px == a["ceil"][t]) & (r > 0)
        opened = ok & ~at_limit & (a["high"][t] >= a["ceil"][t])
        # 先满 60 个有效报价日，再开始累计连板。停牌不把未曾交易的日子算入连板。
        boards = np.where(at_limit & current, prior_board + 1, 0)
        if current.sum() >= 100:
            established = boards[current]
            leaders = int(np.max(established))
            tails = int((established >= 2).sum())
            winners = int((established > 0).sum())
            cracked = int(opened[current].sum())
            size = int(current.sum())
        else:
            leaders = tails = winners = cracked = size = np.nan
        base_return = np.mean(r[ok]) if ok.any() else np.nan

        def excess(mask, min_n):
            live = mask & ok
            return (np.mean(r[live]) - base_return) if live.sum() >= min_n else np.nan

        # 比较昨日强势股与今日市场的表现。样本不用于模拟买入，停牌的收益不可观测。
        follow = excess(prev, 10)
        premium = excess(last_hot, 5)
        scale = np.median(r[ok]) if ok.any() else np.nan
        amount[:] = np.where(ok, f[t, :, 7], 0.0)
        k = max(1, int(np.ceil(0.05 * ok.sum())))
        concentration = (
            np.partition(amount, -k)[-k:].sum() / amount.sum()
            if amount.sum() > 0
            else np.nan
        )
        records.append(
            (
                leaders,
                tails,
                winners,
                cracked,
                size,
                follow,
                premium,
                scale,
                concentration,
            )
        )
        prev = ok & (r >= 3.5) & (r < 9.8) & (f[t, :, 12] > 0)
        last_hot = at_limit
        prior_board = boards
        active_count += ok
    return pd.DataFrame(
        records,
        columns="m_height m_multi m_hits m_broken m_count follow premium median concentration".split(),
    )
