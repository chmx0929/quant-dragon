"""冻结的 1408 组合在离线原始行情上逐日重算，只用于核验。"""

import numpy as np
from scipy.special import ndtri
from engine import a21337_flow as flow, a21337_predict as predict
from engine.a21337_factors import COLUMNS, INDEX, rank_1d
from online.a21337.provider import check

MODELS = ("flow_m100", "flow_m200", "flow_mneg", "flow_w100")


def masks(x, ok):
    """前两层依次要求有效同伴和基本量价。波动分位来自当日完整可报价主板截面。"""
    b = {key: x[:, pos] for key, pos in INDEX.items()}
    group = ok & (b["n"] >= 2) & np.isfinite(b["breadth"]) & np.isfinite(b["g1"])
    fine = (
        group
        & (b["r1"] > -9.6)
        & (b["r1"] < 9.6)
        & (b["price"] >= 2)
        & (b["mean_span20"] < 7)
        & (b["amount"] > 0.05)
        & (b["locked_days20"] < 2)
        & (abs(b["r20"]) < 25)
        & (b["down_vol20"] < 3.8)
        & (b["rank_volatility20"] < 0.55)
    )
    return group, fine


def rank(x, values, valid, eligible, bundle, k=10):
    """四项先在完整合格截面分别作正态分位变换，等权后再筛同群与波动。"""
    n = len(valid)
    check(
        x.shape == (n, len(COLUMNS))
        and values.shape == (n, len(flow.COLUMNS))
        and eligible.shape == (n,)
        and not np.any(eligible & ~valid),
        "排序入参范围异常",
    )
    ok = eligible & flow.availability(values, valid)
    group, fine = masks(x, ok)
    scores = {}
    for key in MODELS:
        forecast = np.full(n, np.nan, np.float32)
        if ok.any():
            forecast[ok] = predict.forecast(bundle, key, x[ok], additional=values[ok])
            check(np.isfinite(forecast[ok]).all(), "模型得分缺失")
        scores[key] = ndtri(np.clip(rank_1d(forecast, ok), 0.0005, 0.9995))
    score = sum(scores[key] for key in MODELS) / len(MODELS)
    indices = np.flatnonzero(ok & np.isfinite(score))
    order = indices[np.argsort(-score[indices], kind="stable")]
    picks = order[fine[order]][:k]
    return picks, score, scores, (ok, group, fine)
