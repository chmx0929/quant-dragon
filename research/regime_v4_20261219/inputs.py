"""只根据当天及此前信息生成可选股票。委托后的报价在另一份数组中按交易日读取。"""

from __future__ import annotations
from dataclasses import dataclass
from typing import NamedTuple
import numpy as np
import pandas as pd
from .breadth import cohort
from .panel import DATA, CACHE, OUT, restore, reproduce, model, cfg

# 每个分支的原始候选和若干替代。每种同一日只产生一只，停在首名，不向下递补。
NAMES = (
    "A",
    "B",
    "Aquality",
    "Bquality",
    "Alag",
    "Blag",
    "Aforce",
    "Bforce",
    "Atrend",
    "Bcatch",
    "Arebound",
    "Bsteady",
)
CUTOFF = 20240101
DIRECT = 20250116
QUOTES = "ref open high low close upper lower factor mark allowed sale valid matched opening st".split()


class Quotes(NamedTuple):
    values: np.ndarray
    index: np.ndarray
    sessions: np.ndarray


@dataclass
class Inputs:
    days: np.ndarray
    frame: pd.DataFrame
    ids: np.ndarray
    stocks: np.ndarray
    features: np.ndarray
    bars: Quotes

    def section(self, start, stop=None):
        sl = slice(
            self.days.searchsorted(start),
            self.days.searchsorted(stop) if stop else None,
        )
        return Inputs(
            self.days[sl],
            self.frame.iloc[sl].reset_index(drop=True),
            self.ids[sl],
            self.stocks,
            self.features,
            self.bars,
        )


def first(mask, score):
    if not np.any(mask):
        return -1
    assert np.all(np.isfinite(score[mask]))
    return int(np.argmax(np.where(mask, score, -np.inf)))


def names_at(x, ok):
    """x 只含 T 这行。避开 gap、前瞻成交可用性、未来极值等任何执行字段。"""
    j, _, _, a = model._rank_parts(x, ok, cfg.LEADER)
    k, _, _, b = model._rank_parts(x, ok, cfg.BREAKOUT)
    a = a["technical"]
    b = b["technical"]
    (
        r,
        r3,
        r5,
        r20,
        body,
        loc,
        amt,
        px,
        vol,
        ma,
        ma20,
        hi10,
        prev,
        rho,
        g,
        g3,
        g5,
        g20,
        wide,
    ) = (
        x[:, [0, 1, 2, 4, 5, 6, 7, 8, 9, 12, 14, 15, 19, 25, 28, 29, 30, 32, 33]]
        .astype(float)
        .T
    )
    short = np.nan_to_num(g5)
    long = np.nan_to_num(g20)
    # 以下分数使用百分点。直接剔除缺失，不取研究缓存里的成交或后验字段。
    quality = (
        2 * loc
        + 2 * wide
        + 2 * rho
        + 0.25 * body
        + 0.20 * g
        + 0.4 * np.minimum(vol, 3)
        - 0.08 * r5
    )
    lag = 0.75 * r + loc + short - r5 + 0.2 * long
    force = (
        2 * wide
        + rho
        + 2 * loc
        + 0.4 * body
        + 0.15 * r
        + 0.3 * g
        + 0.15 * short
        + 0.15 * np.minimum(vol, 4)
    )
    common = (
        ok
        & (px >= 3)
        & (amt >= 1)
        & (np.abs(r) < 9.8)
        & (loc > 0.55)
        & (wide >= 0.5)
        & (g > 0)
        & (rho >= 0.40)
    )
    common &= np.isfinite(r3 + r5 + r20 + vol + body + ma + ma20 + prev + g + rho)
    trend = (
        common
        & (r > 2)
        & (body > 0)
        & (g3 > 0)
        & (prev < 12)
        & (ma >= 3)
        & (vol > 1)
        & (ma20 > 0)
    )
    catch = (
        common
        & (r > 0)
        & (r < 6)
        & (body > 0)
        & (short > 0)
        & (r5 < short)
        & (ma > 0)
        & (prev < 6)
    )
    rebound = common & (r > 0) & (body > 0) & (r5 < 0) & (ma < 1) & (r20 > -20)
    steady = (
        common
        & (r > 1)
        & (r < 7)
        & (body > 0)
        & (ma > 0)
        & (ma20 > 0)
        & (ma20 < 12)
        & (short > 0)
        & (vol > 0.9)
        & (prev < 7)
    )
    return np.array(
        [
            j,
            k,
            first(a, quality),
            first(b, quality),
            first(a, lag),
            first(b, lag),
            first(a, force),
            first(b, force),
            first(trend, force),
            first(catch, lag),
            first(rebound, quality - 0.2 * r5),
            first(steady, quality),
        ],
        dtype=np.int32,
    )


def daily_frame(p):
    m = p.market.copy()
    m["day"] = p.days
    sse = (
        pd.read_csv(DATA / "benchmark/000001.SH.csv", dtype={"trade_date": int})
        .set_index("trade_date")
        .sort_index()
    )
    assert sse.index.is_unique
    m["sse"] = sse.close.reindex(p.days).to_numpy()
    m["sse_1"] = ((sse.close / sse.pre_close - 1) * 100).reindex(p.days).to_numpy()
    assert m.loc[m.day >= 20110101, "sse"].notna().all()
    # 仅以当日主板可报价股票计算量能，无需今日以后上市的样本。
    active = p.valid & np.isfinite(p.f[:, :, 7])
    m["amount"] = np.where(active, p.f[:, :, 7], 0).sum(axis=1, dtype=np.float64)
    m["qty"] = active.sum(axis=1)
    m["per_amount"] = m.amount / m.qty
    m["up_share"] = m["count"] / (m.up + m.down)
    m["lock_ratio"] = m["count"] / (m["count"] + m.broken).clip(lower=1)
    m["retail"] = m.up / (m.up + m.down)
    m["strong_share"] = ((p.f[:, :, 0] > 5) & active).sum(axis=1) / m.qty
    m["drop_share"] = ((p.f[:, :, 0] < -5) & active).sum(axis=1) / m.qty
    m["breadth5"] = ((p.f[:, :, 12] > 0) & active).sum(axis=1) / m.qty
    return m


def build(early):
    tag = "early" if early else "main"
    p = restore(early)
    differences = reproduce(p)
    assert not differences
    m = pd.concat([daily_frame(p), cohort(p)], axis=1)
    assert not (p.eligible & ~p.valid).any()
    j = np.vstack([names_at(p.f[t], p.eligible[t]) for t in range(len(p.days))])
    t, u = np.where(j >= 0)
    # 同日同股共用执行序列。序号 0 固定代表不发单。方向由调度器编码。
    keys, inv = np.unique(
        t.astype(np.int64) * len(p.codes) + j[t, u], return_inverse=True
    )
    src, col = np.divmod(keys, len(p.codes))
    ids = np.zeros(j.shape, dtype=np.int32)
    ids[t, u] = inv + 1
    stocks = np.r_[[str("")], p.codes[col]]
    features = np.zeros((len(keys) + 1, p.f.shape[-1]), np.float32)
    features[1:] = p.f[src, col]
    features[:, [10, 11, 13, 16, 17, 18, 20, 21, 22, 23, 26]] = np.nan
    # 执行价格按证券完整留到面板末日。长停牌不能从样本中消失或提前释放资金。
    CACHE.mkdir(parents=True, exist_ok=True)
    use, offset = np.unique(col, return_inverse=True)
    index = np.vstack(([-1, -1], np.column_stack([src, offset]))).astype("i4")
    bars = np.lib.format.open_memmap(
        CACHE / f"{tag}_quotes.npy",
        mode="w+",
        dtype=np.float64,
        shape=(len(m), len(use), len(QUOTES)),
    )
    for k in range(0, len(m), 32):
        times = np.arange(k, min(len(m), k + 32))
        bars[k : k + 32] = p.bars(times[:, None], use[None, :])
    bars.flush()
    del bars
    np.savez_compressed(
        CACHE / f"{tag}_signal.npz",
        days=p.days,
        ids=ids,
        stocks=stocks,
        index=index,
        features=features,
        cols=m.columns.to_numpy(str),
        values=m.to_numpy(float),
    )
    print(
        tag,
        "日数",
        len(m),
        "池大小",
        len(p.codes),
        "逐股日",
        len(keys),
        "排序可用日",
        (ids > 0).sum(axis=0).tolist(),
        flush=True,
    )


def load(early=False):
    tag = "early" if early else "main"
    with np.load(CACHE / f"{tag}_signal.npz", allow_pickle=False) as z:
        m = pd.DataFrame(z["values"], columns=z["cols"].tolist())
        m.day = z["days"]
        return Inputs(
            z["days"],
            m,
            z["ids"],
            z["stocks"],
            z["features"],
            Quotes(
                np.load(CACHE / f"{tag}_quotes.npy", mmap_mode="r", allow_pickle=False),
                z["index"],
                z["days"],
            ),
        )


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for flag in (False, True):
        build(flag)
