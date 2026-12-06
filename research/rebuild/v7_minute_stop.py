"""T+1 分钟止损研究。触发后在下一根有成交且开盘价高于跌停价的分钟线模拟卖出。"""
from pathlib import Path

import pandas as pd

from engine.v7_execution import sell_price
from engine.v7_limits import halted_at


def stop_fill(position, day, quote, scale, name, stop_pct, directory):
    """返回 (是否触发, 成交时间, 复权成交价)。无成交的触发由调用方保留为待卖。"""
    if day <= position["date"] or not quote:
        return False, None, None
    pending = "minute_stop" in position.get("exit_rules", [])
    threshold = position["entry"] * (1 - stop_pct / 100)
    if not pending and quote["low"] > threshold:
        return False, None, None

    # 当日最低价只用于跳过肯定无触发的整日；成交顺序完全由分钟时间序列决定。
    code = position["code"]
    file = Path(directory) / (code.replace(".", "_") + ".parquet")
    start = pd.Timestamp(day)
    bars = pd.read_parquet(file, columns=["trade_time", "open", "low", "vol"],
                           filters=[("trade_time", ">=", start),
                                    ("trade_time", "<", start + pd.Timedelta(days=1))])
    bars = bars.sort_values("trade_time")
    if len(bars) < 240 or bars["trade_time"].duplicated().any():
        raise ValueError(f"{code} {day} 分钟数据不足以确定止损成交顺序")
    for bar in bars.itertuples():
        if not bar.vol > 0 or halted_at(quote.get("suspend_intervals", ()), bar.trade_time.strftime("%H:%M")):
            continue
        if pending:
            # 原始分钟价格先规整到分，再乘当日因子，和入场价处于同一复权尺度。
            trial = dict(quote, open=round(bar.open, 2) * scale)
            filled = sell_price(trial, code=code, date=day, name=name, scale=scale)
            if filled is not None:
                return True, bar.trade_time.strftime("%H:%M"), filled
        if round(bar.low, 2) * scale <= threshold + 1e-9:
            pending = True
    return pending, None, None
