# -*- coding: utf-8 -*-
"""主力资金流（Tushare `moneyflow`，日频）。

为什么不用 Level2
------------------
Tushare 无十档/逐笔；券商 Level2 只在终端（需 QMT 才有 API）。
`moneyflow` 是最接近「主力真实买卖」的**可回测**替代：
  - 大单（lg）：单笔 20~100 万
  - 特大单（elg）：单笔 > 100 万
  - `net_mf_amount` 为当日净流入（万元）

用法
----
>>> net_inflow(code, as_of, days=5)   # 近 5 日累计净流入（万元）
>>> is_outflow(code, as_of, th=5000)  # 5 日净流出 > 5000 万 ⇒ True
"""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=2048)
def _fetch(code: str, start: str, end: str) -> tuple:
    """返回 ((trade_date, net_mf_amount), ...)，失败返回空元组。"""
    try:
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        import scripts.backtest_plan_portfolio as BP
        pro = BP.TX._pro()
        df = pro.moneyflow(ts_code=code, start_date=start, end_date=end)
        if df is None or not len(df):
            return ()
        out = [(str(r["trade_date"]), float(r["net_mf_amount"] or 0))
               for _, r in df.sort_values("trade_date").iterrows()]
        return tuple(out)
    except Exception:  # noqa: BLE001
        return ()


def net_inflow(code: str, as_of: str, days: int = 5) -> float | None:
    """近 `days` 个交易日累计主力净流入（万元）。无数据返回 None。"""
    import datetime as _dt
    try:
        d0 = _dt.datetime.strptime(as_of, "%Y%m%d")
    except Exception:  # noqa: BLE001
        return None
    # 向前多取 15 个自然日，确保覆盖 days 个交易日
    start = (d0 - _dt.timedelta(days=days * 3 + 10)).strftime("%Y%m%d")
    rows = _fetch(code, start, as_of)
    if not rows:
        return None
    return sum(v for _, v in rows[-days:])


def is_outflow(code: str, as_of: str, th_wan: float = 5000.0, days: int = 5) -> bool:
    """近 `days` 日主力净流出超过 `th_wan`（万元）⇒ True。

    默认 5000 万：约等于中小盘股 5 日成交额的 3~5%，是「明显出货」的量级。
    """
    v = net_inflow(code, as_of, days)
    if v is None:
        return False          # 无数据不误杀
    return v < -abs(th_wan)
