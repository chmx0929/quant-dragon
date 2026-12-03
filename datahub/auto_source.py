# -*- coding: utf-8 -*-
"""统一数据入口（Tushare 优先，失败自动切备用源）。

用法：
    from datahub.auto_source import get_pro
    pro = get_pro()                 # 自动模式（Tushare 可用则用，不可用抛给调用方决定）
    df = auto_daily("20261203")     # 自动：Tushare daily → backup_source.daily

环境变量：
    V7_SOURCE=tushare|auto|backup  （默认 auto）
"""
from __future__ import annotations
import os, sys
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))

MODE = os.environ.get("V7_SOURCE", "auto").lower()


def tushare_pro():
    from scripts.backtest_ab_tx import _pro
    return _pro()


def auto_daily(trade_date: str):
    """日线：Tushare → 东财 → 腾讯。"""
    if MODE in ("tushare", "auto"):
        try:
            df = tushare_pro().daily(trade_date=trade_date)
            if df is not None and len(df) > 1000:
                return df, "tushare"
        except Exception as exc:  # noqa: BLE001
            print(f"[auto_source] Tushare daily 失败（{type(exc).__name__}）", file=sys.stderr)
    from datahub import backup_source as B
    print("[auto_source] 使用备用源（东财/腾讯）", file=sys.stderr)
    return B.daily(trade_date), "backup"


def auto_fund_daily(trade_date: str):
    if MODE in ("tushare", "auto"):
        try:
            df = tushare_pro().fund_daily(trade_date=trade_date)
            if df is not None and len(df) > 100:
                return df, "tushare"
        except Exception as exc:  # noqa: BLE001
            print(f"[auto_source] Tushare fund_daily 失败（{type(exc).__name__}）", file=sys.stderr)
    from datahub import backup_source as B
    return B.fund_daily(trade_date), "backup"


def auto_limit_list(trade_date: str):
    if MODE in ("tushare", "auto"):
        try:
            df = tushare_pro().limit_list_d(trade_date=trade_date, limit_type="U")
            if df is not None and len(df):
                return df, "tushare"
        except Exception as exc:  # noqa: BLE001
            print(f"[auto_source] Tushare limit_list 失败（{type(exc).__name__}）", file=sys.stderr)
    from datahub import backup_source as B
    return B.limit_list(trade_date), "backup"


if __name__ == "__main__":
    df, src = auto_daily(sys.argv[1] if len(sys.argv) > 1 else "20261203")
    print(f"日线 {len(df)} 行，来源={src}")
