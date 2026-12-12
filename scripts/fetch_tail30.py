# -*- coding: utf-8 -*-
"""单点抓取信号日尾盘 30 分钟涨跌（供 pick_v7 实时补齐缓存）。"""
from __future__ import annotations
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def fetch_one(date: str, code: str):
    """返回 tail30（%），失败返回 None。"""
    try:
        from scripts.backtest_ab_tx import _pro
        pro = _pro()
        df = pro.stk_mins(ts_code=code, freq="1min",
                          start_date=f"{date[:4]}-{date[4:6]}-{date[6:]} 09:30:00",
                          end_date=f"{date[:4]}-{date[4:6]}-{date[6:]} 15:00:00")
        from datahub.minute_io import tail30_return
        return tail30_return(df, date)
    except Exception:  # noqa: BLE001
        return None
