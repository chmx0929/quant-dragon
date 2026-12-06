"""基金 OHLC 使用同一复权因子，成交额与官方涨跌幅沿用原始行情。"""
import hashlib
import json
import pickle

import numpy as np
import pandas as pd


def load_industry_etfs(path):
    """记录实际读取内容及行业映射的各自指纹，以便复核运行时版本。"""
    raw = path.read_bytes()
    quotes = pickle.loads(raw)
    mapping = sorted((industry, row["code"]) for industry, row in quotes.items())
    packed = json.dumps(mapping, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return quotes, {"file": path.name, "sha256": hashlib.sha256(raw).hexdigest(),
                    "mapping_sha256": hashlib.sha256(packed).hexdigest(),
                    "industries": len(mapping), "funds": len({code for _, code in mapping}),
                    "price_basis": sorted({row.get("price_basis", "raw_close") for row in quotes.values()})}


def adjust_fund_prices(daily: pd.DataFrame, factors: pd.Series, ref_factor=None) -> pd.DataFrame:
    """输入按交易日索引，默认以最后一个有报价交易日为前复权锚点。"""
    if daily.empty or not daily.index.is_unique or not factors.index.is_unique:
        raise ValueError("基金日线为空或有重复日期")
    out = daily.sort_index().copy()
    factor = factors.reindex(out.index).astype(float)
    ohlc = ["open", "high", "low", "close"]
    prices = out[ohlc].astype(float)
    if (not np.isfinite(factor).all() or (factor <= 0).any()
            or not np.isfinite(prices).all().all() or (prices <= 0).any().any()):
        raise ValueError("有基金报价的日期缺少有效 OHLC 或复权因子")
    anchor = float(factor.iloc[-1] if ref_factor is None else ref_factor)
    if not np.isfinite(anchor) or anchor <= 0:
        raise ValueError("基金复权锚点无效")
    out[ohlc] = prices.mul(factor / anchor, axis=0)
    return out
