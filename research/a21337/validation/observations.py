"""根据已封存的日线生成收盘横截面。市值必须逐日匹配，缺失值不使用今天的市值倒填。"""

from __future__ import annotations

import numpy as np

from engine.a21337_factors import BAR, INDEX, MI, make_factors, market_now, rank_1d
from online.a21337.provider import check


def history(raw, codes, total_mv):
    """对齐 61 个交易日，原价按元，成交额与总市值换算成亿元。"""
    days = list(raw)[-61:]
    check(
        len(days) == 61 and days == sorted(set(days)), "因子预热需要完整的 61 个交易日"
    )
    bars = np.empty((61, len(codes), len(BAR)), np.float64)
    for i, day in enumerate(days):
        frame = raw[day].reindex(codes)
        check(
            day in total_mv and total_mv[day].index.is_unique, day + " 缺少对应的市值"
        )
        bars[i, :, :7] = frame[
            ["open", "high", "low", "pre_close", "close", "adj_factor", "pct_chg"]
        ].to_numpy(float)
        bars[i, :, 6] = bars[i, :, 6].astype(np.float32)
        bars[i, :, 7] = (frame.amount.to_numpy(float) / 100000).astype(np.float32)
        bars[i, :, 8] = (total_mv[day].reindex(codes).to_numpy(float) / 10000).astype(
            np.float32
        )
        bars[i, :, 9:] = frame[["up_limit", "down_limit"]].to_numpy(float)
    return bars


def close_features(panel, bars):
    """同群信息来自截至昨日的建图。这里的个股价格窗口只截止到信号日。"""
    check(bars.shape == (61, len(panel.codes), len(BAR)), "价格面板字段不完整")
    check(
        np.allclose(
            panel.features[panel.valid, 8], bars[-1, panel.valid, 4], rtol=1e-6
        ),
        "因子日线与同群收盘价不符",
    )
    caps = bars[-1, panel.valid, 8]
    check(
        np.isfinite(caps).mean() > 0.99 and np.nanmin(caps) > 0, "有效报价市值覆盖不足"
    )
    x = make_factors(bars, panel.valid, panel.features)
    m = market_now(x, panel.valid)
    check(panel.factor_volume_ratio is not None, "缺少可交易股票的全市场成交额比率")
    m[MI["ratio"]] = float(panel.factor_volume_ratio)
    check(np.isfinite(m).all(), "主板市场变量缺失")
    return x, m


def recent_market(panel, bars, market):
    """前四日使用各自的可报价集合和市值顺序。不能拿今天的股票池回算前几日。"""
    active = panel.recent_valid
    check(
        active is not None
        and active.shape == (5, len(panel.codes))
        and np.array_equal(active[-1], panel.valid),
        "市场历史有效样本不全",
    )
    result = {k: [] for k in ("m1", "adv", "micro", "spread", "micro_adv", "down")}
    for bar, valid in zip(bars[-5:], active):
        size = rank_1d(bar[:, 8].astype(np.float32), valid)[valid].astype(float)
        r = bar[valid, 6]
        check(
            valid.sum() >= 2300
            and np.isfinite(size).mean() > 0.99
            and np.isfinite(r).all(),
            "市场历史价格或市值缺失",
        )
        values = (
            r.mean(),
            np.mean(r > 0),
            np.mean(r[size < 0.1]),
            np.mean(r[size < 0.3]) - np.mean(r[size >= 0.7]),
            np.mean(r[size < 0.1] > 0),
            np.mean(bar[valid, 4] <= bar[valid, 10] + 0.00001),
        )
        for name, v in zip(result, values):
            result[name].append(float(v))
    for name, seq in result.items():
        check(abs(seq[-1] - market[MI[name]]) < 1.0e-9, name + " 市场截面和今日不一致")
    return result


def universe(panel, x, blocked):
    active = panel.valid & ~np.isin(panel.codes, list(blocked))
    price = x[:, INDEX["price"]]
    return (
        active
        & (price >= 1.5)
        & (x[:, INDEX["amount"]] > 0)
        & (x[:, INDEX["cap"]] > 0)
        & (np.abs(x[:, INDEX["r1"]]) <= 10.6)
        & np.isfinite(x[:, INDEX["r20"]])
        & np.isfinite(x[:, INDEX["vol5"]])
    )
