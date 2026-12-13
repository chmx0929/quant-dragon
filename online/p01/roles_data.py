"""日线角色引擎的只读数据入口。正式刷新在 roles_refresh，历史验收另注入边界文件。"""

from __future__ import annotations

from pathlib import Path
import pickle
from types import SimpleNamespace

import numpy as np
import pandas as pd

from config import v7
from engine import v7_universe

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
WARM = DATA / "backtest/v7_prehistory_20220104"
START = "20220104"
RAW = DATA / "backtest/cache/marketx_live_raw.pkl"
BOUNDS = DATA / "limit/price_bounds"


def read(file):
    with file.open("rb") as stream:
        return pickle.load(stream)


def calendar(day):
    index = {
        k: q for k, q in read(WARM / "index.pkl").items() if "20201208" <= k < START
    }
    if len(index) != 261:
        raise ValueError("角色预热需要完整的 261 个交易日")
    index.update(
        {
            k: q
            for k, q in read(DATA / "index/sse_daily.pkl").items()
            if START <= k <= day
        }
    )
    if day not in index or START not in index:
        raise ValueError(f"上证日历缺失 {day}")
    days = sorted(index)
    close = np.array([index[d]["close"] for d in days], dtype=float)
    if not (np.isfinite(close) & (close > 0)).all():
        raise ValueError("上证指数收盘价不完整")
    return days, close


def population(master, days):
    """历史退市股保留至退市日。用生效日区间复现 stock_name 对重叠记录的优先次序。"""
    codes = sorted(
        c
        for c, (board, listed, end) in master["stocks"].items()
        if board == "主板"
        and listed
        and listed <= days[-1]
        and (not end or end > days[0])
        and not v7.is_excluded_code(c)
    )
    dates = np.asarray(days)
    valid = np.zeros((len(days), len(codes)), bool)
    delisted = np.zeros_like(valid)
    seasoned = np.zeros_like(valid)
    for j, c in enumerate(codes):
        _, listed, end = master["stocks"][c]
        first = dates.searchsorted(listed)
        last = dates.searchsorted(end) if end else len(dates)
        for since, until, name in reversed(master["names"].get(c, ())):
            a = max(first, dates.searchsorted(since))
            b = min(last, dates.searchsorted(until, "right")) if until else last
            valid[a:b, j] = bool(name) and "ST" not in name.upper() and "退" not in name
        delisted[last:, j] = True
        seasoned[first + v7.MIN_LIST_DAYS :, j] = True
    return codes, valid, seasoned, delisted


def reprice(p):
    """原价只在自身交易日乘因子。停牌只延续盯市价，不能充当真实收盘或有效同伴。"""
    priced = np.isfinite(p.close)
    if (priced != np.isfinite(p.open)).any() or np.any(
        priced
        & ~(
            np.isfinite(p.factor)
            & (p.factor > 0)
            & (p.close > 0)
            & (p.open > 0)
            & np.isfinite(p.amount)
            & (p.amount > 0)
            & np.isfinite(p.pct)
            & (p.pre_close > 0)
            & np.isfinite(p.pre_close)
        )
    ):
        raise ValueError("主板原价、成交额、涨幅、官方前收或复权因子不完整")
    p.adj = p.close * p.factor
    p.mark = pd.DataFrame(p.adj).ffill().to_numpy()
    p.suitable = p.valid & p.seasoned
    p.available = p.suitable & priced
    p.ret = np.full_like(p.mark, np.nan)
    p.ret[1:] = p.mark[1:] / p.mark[:-1] - 1
    p.ret[p.delisted] = -1.0
    prior = np.zeros_like(p.suitable)
    prior[1:] = p.suitable[:-1] & np.isfinite(p.mark[:-1])
    use = prior & np.isfinite(p.ret)
    p.market = np.cumprod(
        1 + np.where(use, p.ret, 0.0).sum(axis=1) / np.maximum(1, use.sum(axis=1))
    )
    return p


def regular(upper, lower):
    return (
        np.isfinite(upper)
        & np.isfinite(lower)
        & (upper > lower)
        & (lower > 0)
        & np.logical_not(
            ((upper == 99999.999) | (upper == 999999.999)) & (lower == 0.01)
        )
    )


def check_bounds(p, i, limits):
    """必须覆盖有报价的主板股票。无常规限价的哨兵不计入同伴，禁止用昨收推算涨跌停。"""
    hi, lo = np.array([limits.get(c, (np.nan, np.nan)) for c in p.codes], dtype=float).T
    quoted = np.isfinite(p.close[i])
    bounded = regular(hi, lo)
    if np.any(quoted & ~(np.isfinite(hi) & np.isfinite(lo) & (hi > lo) & (lo > 0))):
        raise ValueError(f"{p.days[i]} 当日官方价格边界不完整")
    for value in (p.open[i], p.close[i]):
        if np.any(quoted & bounded & ((value < lo - 1e-8) | (value > hi + 1e-8))):
            raise ValueError(f"{p.days[i]} 原价越界，请核查行情复权状态")
    p.bounded[i] = bounded


def build_panel(day, *, raw_file=RAW, limits=None, all_sectors=False):
    """只计算到指定收盘日。生产只需末日边界，验收程序逐日传入历史边界。"""
    days, index = calendar(day)
    master = read(v7_universe.CACHE)
    if master["through"] < day:
        raise ValueError("证券主表落后于行情日")
    codes, valid, seasoned, delisted = population(master, days)
    col = {code: j for j, code in enumerate(codes)}
    p = SimpleNamespace(
        days=days,
        pos={d: i for i, d in enumerate(days)},
        codes=codes,
        col=col,
        master=master,
        valid=valid,
        seasoned=seasoned,
        delisted=delisted,
        bounded=np.zeros_like(valid),
        index=index,
    )
    prefix = p.pos[START]
    raw = read(raw_file)
    if sorted(d for d in raw if d <= day) != days[prefix:]:
        raise ValueError("原价交易日与上证日历不一致")
    # 行业等权基准沿用 P01 的全市场成分，角色收益和买入资格只取主板。
    start = 0 if all_sectors else max(0, len(days) - v7.START_TDAYS)
    p.sector_start = start
    warm = read(WARM / "market.pkl") if start < prefix else {}
    universe = sorted(
        {c for d in days[start:] for c in (warm[d] if d < START else raw[d])}
    )
    p.all_codes = universe
    p.all_col = {c: j for j, c in enumerate(universe)}
    p.all_pct = np.full((len(days) - start, len(universe)), np.nan)
    p.all_amount = np.full_like(p.all_pct, np.nan)
    fields = ("open", "close", "pre_close", "pct_chg", "amount")
    arrays = {field: np.full(valid.shape, np.nan) for field in fields}
    p.factor = np.full(valid.shape, np.nan)
    for i, d in enumerate(days[:prefix]):
        frame = read(WARM / "raw" / f"{d}.pkl").reindex(codes)
        for field in fields:
            arrays[field][i] = frame[field].to_numpy(dtype=float)
        p.factor[i] = frame["adj_factor"].to_numpy(dtype=float)
    p.counts = {}
    for i, d in enumerate(days):
        if i < min(prefix, start):
            continue
        rows = warm[d] if i < prefix else raw.pop(d)
        p.counts[d] = len(rows)
        if not rows:
            raise ValueError(f"{d} 全市场日线为空")
        if i >= start:
            idx = [p.all_col[c] for c in rows]
            p.all_pct[i - start, idx] = [r.get("pct_chg") for r in rows.values()]
            p.all_amount[i - start, idx] = [r.get("amount") for r in rows.values()]
        if i >= prefix:
            selected = [(col[c], r) for c, r in rows.items() if c in col]
            idx = [j for j, _ in selected]
            for field in fields:
                arrays[field][i, idx] = [q.get(field) for _, q in selected]
    del raw, warm
    p.open, p.close, p.pre_close, p.pct, p.amount = arrays.values()
    factors = read(DATA / "adj/adj_factor.pkl")
    for i, d in enumerate(days[prefix:], prefix):
        if not factors.get(d):
            raise ValueError(f"{d} 缺少当日因子")
        p.factor[i] = [factors[d].get(c) for c in codes]
    del factors
    reprice(p)
    if limits is None:
        limits = read(BOUNDS / f"limits_{day}.pkl")
    check_bounds(p, -1, limits)
    return p
