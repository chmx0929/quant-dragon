"""D01 四个固定的收盘候选。每行只依赖本日和过去信息。"""
import numpy as np

PATTERNS = ("panic", "repair", "quiet", "trend")


def shortlist(p, end):
    """按日期保存每个机制首选股票的列号。空缺用 -1。首个信号至少有 24 个连续合格日。"""
    n = len(p.days)
    upto = sum(d <= end for d in p.days)
    signals = {key: np.full(n, -1, dtype=int) for key in PATTERNS}
    px = p.close[:upto] * p.factor[:upto]
    r = np.full(px.shape, np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        r[1:] = px[1:] / px[:-1] - 1
    valid = p.valid[:upto] & np.isfinite(px) & (px > 0)
    for quotes in (p.open, p.high, p.low, p.close, p.amount):
        q = quotes[:upto]
        valid &= np.isfinite(q) & (q > 0)
    valid &= (p.low[:upto] <= p.close[:upto]) & (p.high[:upto] >= p.close[:upto])
    # 当日广度按交易所参考价算涨跌，就算个股此前停牌也不把复牌后的方向记成 0。
    known = valid & np.isfinite(p.pre_close[:upto]) & (p.pre_close[:upto] > 0)
    total = known.sum(axis=1)
    positive = (known & (p.close[:upto] > p.pre_close[:upto])).sum(axis=1)
    breadth = np.divide(positive, total, out=np.full(upto, np.nan), where=total > 0)

    for i in range(23, upto):
        ok = (valid[i-23:i+1].all(axis=0) & (p.high[i] > p.low[i])
              & (p.close[i] >= 3) & (p.amount[i] >= 30_000) & (r[i] >= -0.08 - 1e-12))
        js = np.flatnonzero(ok)
        if not js.size:
            continue
        js = js[np.median(p.amount[i-19:i+1, js], axis=0) >= 50_000]
        if not js.size:
            continue

        def first(name, mask, order):
            target = np.flatnonzero(mask)
            if target.size:
                signals[name][i] = js[target[np.argmin(order[target])]]

        today = r[i, js]
        move = px[i, js] / px[i-3, js] - 1
        if breadth[i] <= .20:
            first("panic", (today <= -.03 + 1e-12) & (move <= -.08 + 1e-12), move)
        if breadth[i-1] <= .25 and breadth[i] >= .60:
            prior = px[i-1, js] / px[i-4, js] - 1
            first("repair", (prior <= -.06 + 1e-12) & (today > 1e-12) & (today <= .04 + 1e-12), prior)

        ratio = p.amount[i, js] / p.amount[i-20:i, js].mean(axis=0)
        move5 = px[i, js] / px[i-5, js] - 1
        prior20 = px[i-3, js] / px[i-23, js] - 1
        quiet = ((move5 <= -.05 + 1e-12) & (today >= -.05 - 1e-12) & (today <= -.01 + 1e-12)
                 & (r[i-2:i+1, js] < -1e-12).all(axis=0) & (ratio < 1))
        if quiet.any():
            first("quiet", quiet, np.std(r[i-20:i, js], axis=0))
        trend = ((prior20 >= .10 - 1e-12) & (move <= -.04 + 1e-12)
                 & (today < -1e-12) & (r[i-1, js] < -1e-12) & (ratio <= .70))
        first("trend", trend, ratio)
    return signals
