"""收盘后验证开盘集合竞价。只用于已提交委托的日终估值，不进入今日或昨日的排名。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import provider as src


def matched(raw, report):
    """仅接受量额均为正、均价自洽且竞价价与日线开盘相符的记录。"""
    frame = report.reindex(raw.index)
    px, vol, amount = (frame[k].to_numpy(float) for k in ("price", "vol", "amount"))
    op = raw.open.to_numpy(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        valid = (
            np.isfinite(px + vol + amount + op)
            & (vol > 0)
            & (amount > 0)
            & (px > 0)
            & (abs(px - op) <= 0.0051)
            & (abs(amount / vol - px) <= np.maximum(0.011, px * 0.001))
        )
    return sorted(raw.index[valid].tolist())


def collect(pro, day, raw):
    """开盘证据缺失时只允许不利估值。原始报价和是否匹配同时封存以便复核。"""
    try:
        data = src.query(
            pro, "stk_auction", "ts_code,trade_date,price,vol,amount", trade_date=day
        )
        src.check(
            3500 < len(data) < 8000
            and data.trade_date.eq(day).all()
            and data.ts_code.is_unique,
            "竞价源不完整或日期异常",
        )
        rows = data.set_index("ts_code")[["price", "vol", "amount"]].sort_index()
        codes = matched(raw, rows)
        # 仅保存有效观测。复核时可以用封存量价和原始日线重建证据范围。
        ok = rows.loc[codes].astype(float)
        evidence = [
            [str(i), float(px), float(vol), float(amount)]
            for i, px, vol, amount in ok.itertuples(index=True, name=None)
        ]
        return dict(
            day=day,
            source="stk_auction",
            covered=len(rows),
            matched=codes,
            evidence=evidence,
            warning="",
        )
    except (src.InputError, ValueError, TypeError, KeyError):
        return dict(
            day=day,
            source="unavailable",
            covered=0,
            matched=[],
            warning="缺少有效开盘竞价证明，日终只按不利边界估值，需核对实际委托",
        )


def verify(block, day, raw):
    """独立核对封存的量价记录。不能用事后重新获取的成交证明改写旧账。"""
    src.check(
        block["day"] == day and block["source"] in ("stk_auction", "unavailable"),
        "竞价快照来源或日期不符",
    )
    selected = block["matched"]
    if block["source"] == "unavailable":
        src.check(
            not selected and not block.get("evidence") and block["covered"] == 0,
            "无竞价来源时不应有开盘成交改善",
        )
        return
    data = pd.DataFrame(
        block["evidence"], columns=["code", "price", "vol", "amount"]
    ).set_index("code")
    src.check(
        data.index.is_unique
        and data.index.tolist() == selected
        and set(selected) <= set(raw.index)
        and len(selected) <= block["covered"] < 8000
        and matched(raw, data) == selected,
        "竞价成交证据与原始日行情不一致",
    )
