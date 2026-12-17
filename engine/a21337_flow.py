"""收盘资金流因子。只接收同一交易日及更早的可见数据，同群成员由前一日确定。"""

from __future__ import annotations

import numpy as np
from .a21337_factors import rank_1d

BASIC = "total_mv circ_mv turnover_rate turnover_rate_f volume_ratio".split()
FUNDS = "buy_sm_amount sell_sm_amount buy_md_amount sell_md_amount buy_lg_amount sell_lg_amount buy_elg_amount sell_elg_amount net_mf_amount".split()

KEYS = "f_float f_free f_turn f_volume f_net f_big f_small f_huge f_block f_large".split()
GROUP = "f_net f_big f_small f_block".split()
ROLL = "f_free f_turn f_net f_big f_small f_huge f_block f_large".split()
COLUMNS = (
    KEYS
    + [q + str(n) for n in (5, 20) for q in ROLL]
    + ["rf_" + q for q in KEYS]
    + ["peer_" + q + s for q in GROUP for s in ("", "_pos", "_delta")]
)


def rows(frame, amount):
    # 分档资金流采用万元，日成交额为亿元。异常分档数据保持缺失，不能填 0。
    assert frame.ndim == 2 and frame.shape == (len(amount), 14)
    b = frame.astype(np.float64)
    amt = amount.astype(np.float64) * 1.0e4
    total, circ, turn, free, vol = b[:, :5].T
    buy_s, sell_s, buy_m, sell_m, buy_l, sell_l, buy_x, sell_x, net = b[:, 5:14].T
    blocks = buy_l + buy_x + sell_l + sell_x
    gross = (blocks + buy_s + sell_s + buy_m + sell_m) * 0.5
    with np.errstate(invalid="ignore", divide="ignore"):
        ok = (amt > 0) & (gross / amt >= 0.80) & (gross / amt <= 1.20)
        flows = np.column_stack(
            (
                net,
                buy_l - sell_l + buy_x - sell_x,
                buy_s - sell_s,
                buy_x - sell_x,
                blocks * 0.5,
                (buy_l + sell_l) * 0.5,
            )
        )
        flows[~ok] = np.nan
        values = np.column_stack((circ / total, free, turn, vol, flows / amt[:, None]))
    values[~np.isfinite(values)] = np.nan
    return values.astype(np.float32)


def now(history, valid, members):
    score = history[-1]
    out = [score]
    keys = [KEYS.index(k) for k in ROLL]
    for w in (5, 20):
        z = history[-w:, :, keys]
        n = np.isfinite(z).sum(axis=0)
        avg = np.nansum(z, axis=0, dtype=np.float64) / np.maximum(n, 1)
        avg[n < w * 0.8] = np.nan
        out.append(avg)
    out.append(np.column_stack([rank_1d(v, valid) for v in score.T]))
    assert not (members == np.arange(len(valid))[:, None]).any()
    j = np.maximum(0, members)
    peers = (members >= 0) & valid[j]
    for key in GROUP:
        v = score[:, KEYS.index(key)]
        values = v[j]
        good = peers & np.isfinite(values)
        count = good.sum(axis=1)
        avg = np.where(good, values, 0.0).sum(axis=1, dtype=np.float64) / np.maximum(1, count)
        pos = (good & (values > 0.0)).sum(axis=1) / np.maximum(1, count)
        avg[count < 2] = np.nan
        pos[count < 2] = np.nan
        out.append(np.column_stack((avg, pos, v - avg)))
    return np.column_stack(out).astype(np.float32)


MINIMUM_COVERAGE = 0.95


def availability(flow, valid):
    """分档金额需和日成交额相符。全市场缺失过多时停新买，个别缺失时只跳过该证券。"""
    usable = np.isfinite(flow[..., 4])
    coverage = (usable & valid).sum(axis=-1) / np.maximum(1, valid.sum(axis=-1))
    return usable & np.expand_dims(coverage > MINIMUM_COVERAGE, -1)
